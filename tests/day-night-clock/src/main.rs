//! Replays the day-night-field clock fixtures through the pinned engine's host clock capability.
//!
//! Built by `scripts/check-day-night-clock.py --engine-checkout` against `ascii-runtime` at the
//! reviewed pin. Input (stdin, JSON): phase tables as `[phase, start, end]` rules plus a default,
//! and scenarios as lists of `[weekday, minute_of_day]` civil times. For every step the harness
//! sets a fixture `WallClock` to that civil time and records `Schedule::assignment_at` and the
//! transition `ScheduleEvaluator::evaluate_clock` reports. It never reads the OS clock.

use std::cell::Cell;
use std::collections::BTreeMap;
use std::io::Read as _;
use std::process::ExitCode;

use ascii_runtime::schedule::{
    DaySet, LocalTime, Schedule, ScheduleEvaluator, ScheduleRule, WallClock, Weekday,
};
use serde_json::{Value, json};

const ENGINE_API: [&str; 4] = [
    "ascii_runtime::schedule::LocalTime",
    "ascii_runtime::schedule::WallClock",
    "ascii_runtime::schedule::Schedule",
    "ascii_runtime::schedule::ScheduleEvaluator",
];

/// The civil time the host adapter would report; the fixture sets it before each evaluation.
struct FixtureClock(Cell<LocalTime>);

impl WallClock for FixtureClock {
    fn local_now(&self) -> LocalTime {
        self.0.get()
    }
}

fn weekday(name: &str) -> Result<Weekday, String> {
    Ok(match name {
        "Mon" => Weekday::Mon,
        "Tue" => Weekday::Tue,
        "Wed" => Weekday::Wed,
        "Thu" => Weekday::Thu,
        "Fri" => Weekday::Fri,
        "Sat" => Weekday::Sat,
        "Sun" => Weekday::Sun,
        other => return Err(format!("unknown weekday {other:?}")),
    })
}

fn minute(value: &Value, what: &str) -> Result<u16, String> {
    value
        .as_u64()
        .and_then(|number| u16::try_from(number).ok())
        .ok_or_else(|| format!("{what} is not a minute"))
}

fn text<'a>(value: &'a Value, what: &str) -> Result<&'a str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is not a string"))
}

fn list<'a>(value: &'a Value, what: &str) -> Result<&'a Vec<Value>, String> {
    value
        .as_array()
        .ok_or_else(|| format!("{what} is not a list"))
}

fn schedule(table: &Value, name: &str) -> Result<Schedule, String> {
    let mut rules = Vec::new();
    for (index, rule) in list(&table["rules"], name)?.iter().enumerate() {
        let what = format!("{name}.rules[{index}]");
        let parts = list(rule, &what)?;
        if parts.len() != 3 {
            return Err(format!("{what} must be [phase, start, end]"));
        }
        let built = ScheduleRule::new(
            text(&parts[0], &what)?,
            DaySet::ALL,
            minute(&parts[1], &what)?,
            minute(&parts[2], &what)?,
        )
        .map_err(|error| format!("{what}: the engine rejects the rule: {error}"))?;
        rules.push(built);
    }
    let default = text(&table["default"], name)?.to_owned();
    Ok(Schedule::new(rules, Some(default)))
}

fn transition(reported: Option<Option<String>>) -> Value {
    match reported {
        None => Value::Null,
        Some(Some(target)) => Value::String(target),
        // The fixture tables always carry a default, so "no assignment" is a harness failure.
        Some(None) => Value::String("<no assignment>".to_owned()),
    }
}

fn run(input: &Value) -> Result<Value, String> {
    let mut tables = BTreeMap::new();
    let table_map = input["tables"]
        .as_object()
        .ok_or("tables is not an object")?;
    for (name, table) in table_map {
        tables.insert(name.as_str(), schedule(table, name)?);
    }
    let mut results = Vec::new();
    for scenario in list(&input["scenarios"], "scenarios")? {
        let name = text(&scenario["name"], "scenario name")?;
        let table = text(&scenario["table"], name)?;
        let plan = tables
            .get(table)
            .ok_or_else(|| format!("{name}: unknown table {table}"))?;
        let mut evaluator = ScheduleEvaluator::new(plan.clone());
        let clock = FixtureClock(Cell::new(LocalTime {
            weekday: Weekday::Mon,
            minute_of_day: 0,
        }));
        let mut steps = Vec::new();
        for (index, step) in list(&scenario["steps"], name)?.iter().enumerate() {
            let what = format!("{name} step {index}");
            let parts = list(step, &what)?;
            if parts.len() != 2 {
                return Err(format!("{what} must be [weekday, minute_of_day]"));
            }
            let time = LocalTime {
                weekday: weekday(text(&parts[0], &what)?)?,
                minute_of_day: minute(&parts[1], &what)?,
            };
            clock.0.set(time);
            let assignment = plan.assignment_at(clock.local_now()).map(str::to_owned);
            let reported = evaluator.evaluate_clock(&clock);
            steps.push(json!({
                "assignment": assignment,
                "transition": transition(reported),
            }));
        }
        results.push(json!({ "name": name, "steps": steps }));
    }
    Ok(json!({ "engine_api": ENGINE_API, "results": results }))
}

fn main() -> ExitCode {
    let mut raw = String::new();
    if let Err(error) = std::io::stdin().read_to_string(&mut raw) {
        eprintln!("cannot read stdin: {error}");
        return ExitCode::FAILURE;
    }
    let input: Value = match serde_json::from_str(&raw) {
        Ok(value) => value,
        Err(error) => {
            eprintln!("input is not JSON: {error}");
            return ExitCode::FAILURE;
        }
    };
    match run(&input) {
        Ok(output) => {
            println!("{output}");
            ExitCode::SUCCESS
        }
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}
