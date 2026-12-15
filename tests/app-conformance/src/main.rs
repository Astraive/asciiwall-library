//! Replays library catalog conformance cases through the application verifier.
//!
//! Built by `scripts/app-conformance.py` against `ascii-library` from the reviewed engine pin in
//! `schemas/engine-schema-lock.json`, so the library's Python validator and the application's
//! `ascii_library::verify_catalog` are held to one byte-exact answer. Input is a JSON file of cases;
//! output is one JSON array of results on stdout. Nothing here touches the network or the disk
//! beyond reading the input file.
//!
//! Input with `"mode": "compatibility"` or `"mode": "registry"` is handled by [`compat`] (LIB-005);
//! `"mode": "rotation"` replays a trust-root drill through [`rotation`] (LREL-003).

use std::{env, fs, process::ExitCode};

mod compat;
mod rotation;

use ascii_library::{Envelope, Freshness, TrustStore, verify_catalog};
use ed25519_dalek::{Signer, SigningKey};
use serde_json::{Value, json};

fn hex_decode(text: &str) -> Vec<u8> {
    assert!(text.len() % 2 == 0, "odd hex length");
    (0..text.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&text[i..i + 2], 16).expect("hex digit"))
        .collect()
}

fn array32(text: &str) -> [u8; 32] {
    hex_decode(text).try_into().expect("32-byte hex")
}

fn freshness_name(freshness: Freshness) -> &'static str {
    match freshness {
        Freshness::Fresh => "fresh",
        Freshness::Expired => "expired",
        Freshness::NotYetPublished => "not-yet-published",
    }
}

fn run_case(case: &Value, keys: &[(String, [u8; 32], [u8; 32])]) -> Value {
    let name = case["name"].as_str().unwrap_or("?");
    let mut catalog = hex_decode(case["catalog_hex"].as_str().expect("catalog_hex"));
    if let Some(pad) = case.get("pad_to").and_then(Value::as_u64) {
        catalog.resize(pad as usize, b' ');
    }
    let mut trust = TrustStore::new();
    for (key_id, public, _) in keys {
        trust.add_key(key_id, *public).expect("trusted test key");
    }
    if let (Some(catalog_id), Some(sequence)) = (
        case.get("accepted_catalog_id").and_then(Value::as_str),
        case.get("accepted_sequence").and_then(Value::as_u64),
    ) {
        trust.set_accepted_sequence(catalog_id, sequence);
    }
    let envelope_bytes = match case.get("envelope_hex").and_then(Value::as_str) {
        Some(text) => hex_decode(text),
        None => {
            // Sign the exact bytes with the first test key, as a trusted release job would.
            let (key_id, _, seed) = &keys[0];
            let signing = SigningKey::from_bytes(seed);
            let mut message = ascii_library::CATALOG_DOMAIN_SEPARATOR.to_vec();
            message.extend_from_slice(&catalog);
            let signature = signing.sign(&message);
            use base64::Engine as _;
            let text = base64::engine::general_purpose::STANDARD.encode(signature.to_bytes());
            serde_json::to_vec(&json!({"scheme": "ed25519", "key_id": key_id, "signature": text}))
                .expect("envelope")
        }
    };
    let envelope = match Envelope::parse(&envelope_bytes) {
        Ok(envelope) => envelope,
        Err(error) => {
            return json!({"name": name, "result": error.code.as_str(), "location": error.location});
        }
    };
    match verify_catalog(&catalog, &envelope, &trust) {
        Ok(trusted) => {
            let mut out = json!({"name": name, "result": "accept", "key_id": trusted.key_id(),
                "entries": trusted.catalog().entries.len()});
            if let Some(now) = case.get("now_unix").and_then(Value::as_i64) {
                out["freshness"] = json!(freshness_name(trusted.freshness(now)));
                out["remote_install"] = json!(trusted.allows_remote_install(now));
            }
            out
        }
        Err(error) => json!({"name": name, "result": error.code.as_str(), "location": error.location}),
    }
}

fn main() -> ExitCode {
    let Some(path) = env::args().nth(1) else {
        eprintln!("usage: app-conformance <cases.json>");
        return ExitCode::from(2);
    };
    let input: Value = serde_json::from_slice(&fs::read(path).expect("read cases")).expect("cases JSON");
    match input.get("mode").and_then(Value::as_str) {
        Some("registry") => {
            println!("{}", serde_json::to_string(&compat::registry()).expect("registry"));
            return ExitCode::SUCCESS;
        }
        Some("rotation") => {
            println!("{}", serde_json::to_string(&rotation::run(&input)).expect("results"));
            return ExitCode::SUCCESS;
        }
        Some("compatibility") => {
            let results: Vec<Value> =
                input["cases"].as_array().expect("cases").iter().map(compat::run_case).collect();
            println!("{}", serde_json::to_string(&results).expect("results"));
            return ExitCode::SUCCESS;
        }
        _ => {}
    }
    let keys: Vec<(String, [u8; 32], [u8; 32])> = input["keys"]
        .as_array()
        .expect("keys")
        .iter()
        .map(|key| {
            (
                key["key_id"].as_str().expect("key_id").to_owned(),
                array32(key["public_hex"].as_str().expect("public_hex")),
                array32(key["seed_hex"].as_str().expect("seed_hex")),
            )
        })
        .collect();
    let results: Vec<Value> = input["cases"]
        .as_array()
        .expect("cases")
        .iter()
        .map(|case| run_case(case, &keys))
        .collect();
    println!("{}", serde_json::to_string(&results).expect("results"));
    ExitCode::SUCCESS
}
