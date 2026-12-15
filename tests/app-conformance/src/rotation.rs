//! LREL-003: replays a stateful trust-root drill through `ascii_library::trust_root`.
//!
//! Each case is `load_pinned`, `rotate` or `catalog`. A successful `load_pinned`/`rotate` replaces
//! the current root; a successful `catalog` with `commit: true` commits the accepted
//! `(sequence, digest)`. Output: one `{name, result[, freshness, root_version]}` per case, where
//! `result` is `accept` or the stable `ErrorCode` string.

use ascii_library::{CatalogTrustState, Envelope, TrustRoot, verify_catalog_with_root};
use serde_json::{Value, json};

use crate::{freshness_name, hex_decode};

pub fn run(input: &Value) -> Vec<Value> {
    let mut root: Option<TrustRoot> = None;
    let mut state = CatalogTrustState::new();
    let mut out = Vec::new();
    for case in input["cases"].as_array().expect("cases") {
        let name = case["name"].as_str().unwrap_or("?");
        let now = case["now"].as_i64().expect("now");
        let result = match case["op"].as_str().expect("op") {
            "load_pinned" => {
                let bytes = hex_decode(case["root_hex"].as_str().expect("root_hex"));
                let sigs = hex_decode(case["signatures_hex"].as_str().expect("signatures_hex"));
                let namespace = case["namespace"].as_str().expect("namespace");
                match TrustRoot::load_pinned(&bytes, &sigs, namespace, now) {
                    Ok(next) => {
                        let version = next.version();
                        root = Some(next);
                        json!({"name": name, "result": "accept", "root_version": version})
                    }
                    Err(error) => json!({"name": name, "result": error.code.as_str()}),
                }
            }
            "rotate" => {
                let bytes = hex_decode(case["root_hex"].as_str().expect("root_hex"));
                let sigs = hex_decode(case["signatures_hex"].as_str().expect("signatures_hex"));
                let current = root.as_ref().expect("a pinned root precedes rotation");
                match current.verify_rotation(&bytes, &sigs, now) {
                    Ok(next) => {
                        let version = next.version();
                        root = Some(next);
                        json!({"name": name, "result": "accept", "root_version": version})
                    }
                    Err(error) => json!({"name": name, "result": error.code.as_str()}),
                }
            }
            _ => {
                let bytes = hex_decode(case["catalog_hex"].as_str().expect("catalog_hex"));
                let envelope_bytes = hex_decode(case["envelope_hex"].as_str().expect("envelope_hex"));
                let current = root.as_ref().expect("a pinned root precedes catalogs");
                match Envelope::parse(&envelope_bytes) {
                    Err(error) => json!({"name": name, "result": error.code.as_str()}),
                    Ok(envelope) => match verify_catalog_with_root(current, &state, &bytes, &envelope, now) {
                        Ok(rooted) => {
                            let freshness = freshness_name(rooted.trusted().freshness(now));
                            let version = rooted.root_version();
                            if case["commit"].as_bool().unwrap_or(false) {
                                state.commit(&rooted);
                            }
                            json!({"name": name, "result": "accept", "freshness": freshness, "root_version": version})
                        }
                        Err(error) => json!({"name": name, "result": error.code.as_str()}),
                    },
                }
            }
        };
        out.push(result);
    }
    out
}
