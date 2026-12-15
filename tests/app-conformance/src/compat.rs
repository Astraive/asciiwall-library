//! LIB-005: replays library compatibility cases through `ascii_package::evaluate_compatibility`
//! and reports the engine registry facts a named engine pin really has.
//!
//! The library evaluates compatibility in stdlib Python (`scripts/check-compatibility.py`) so the
//! committed matrix can be rechecked without an engine checkout. This module holds that evaluator
//! to the engine's own answer at each named pin: the same manifest, scene and host profile must
//! produce the same stored validity, activation, reason codes, notes and fallback decision.

use std::collections::{BTreeMap, BTreeSet};

use ascii_package::{
    Activation, Capability, CodecKind, DeviceBudgets, FallbackConsent, FallbackDecision,
    FormatSupport, HostProfile, MAX_EXPANDED_BYTES, Manifest, MigrationRegistry, PackageFacts,
    SCENE_EXTENSION_DESCRIPTORS, SCENE_NODE_DESCRIPTORS, SceneFeedState, SemVer, StoredValidity,
    Trust, VersionAxis, decide_fallback, evaluate_compatibility, validate_scene,
};
use serde_json::{Value, json};

const MAX_PROBED_SCENE_MINOR: u32 = 32;

fn capability(name: &str) -> Capability {
    match name {
        "pointer-position" => Capability::PointerPosition,
        "pointer-buttons" => Capability::PointerButtons,
        "window-rectangles" => Capability::WindowRectangles,
        "window-state" => Capability::WindowState,
        "local-clock" => Capability::LocalClock,
        other => panic!("unknown capability {other}"),
    }
}

fn feed_state(name: &str) -> SceneFeedState {
    match name {
        "supported" => SceneFeedState::Supported,
        "unknown" => SceneFeedState::Unknown,
        "unavailable" => SceneFeedState::Unavailable,
        "denied" => SceneFeedState::Denied,
        "unsupported" => SceneFeedState::Unsupported,
        other => panic!("unknown feed state {other}"),
    }
}

#[cfg_attr(not(feature = "engine-host-profile"), allow(dead_code))]
fn capability_name(capability: Capability) -> &'static str {
    match capability {
        Capability::PointerPosition => "pointer-position",
        Capability::PointerButtons => "pointer-buttons",
        Capability::WindowRectangles => "window-rectangles",
        Capability::WindowState => "window-state",
        Capability::LocalClock => "local-clock",
    }
}

#[cfg_attr(not(feature = "engine-host-profile"), allow(dead_code))]
fn feed_state_name(state: SceneFeedState) -> &'static str {
    match state {
        SceneFeedState::Supported => "supported",
        SceneFeedState::Unknown => "unknown",
        SceneFeedState::Unavailable => "unavailable",
        SceneFeedState::Denied => "denied",
        SceneFeedState::Unsupported => "unsupported",
    }
}

fn codec(name: &str) -> CodecKind {
    match name {
        "image-decode" => CodecKind::ImageDecode,
        "video-decode" => CodecKind::VideoDecode,
        other => panic!("unknown codec {other}"),
    }
}

fn strings(value: &Value) -> BTreeSet<String> {
    value
        .as_array()
        .expect("string array")
        .iter()
        .map(|item| item.as_str().expect("string").to_owned())
        .collect()
}

fn supports(value: &Value) -> Vec<FormatSupport> {
    value
        .as_array()
        .expect("support array")
        .iter()
        .map(|pair| FormatSupport {
            major: pair[0].as_u64().expect("major") as u32,
            max_minor: pair[1].as_u64().expect("max minor") as u32,
        })
        .collect()
}

/// Builds a host profile from the library's JSON spelling (see `schemas/compatibility-matrix.json`).
pub fn host_profile(profile: &Value) -> HostProfile {
    HostProfile {
        app_version: SemVer::parse(profile["app_version"].as_str().expect("app_version"))
            .expect("profile app_version is SemVer"),
        package_formats: supports(&profile["package_formats"]),
        scene_versions: supports(&profile["scene_versions"]),
        clip_binary_versions: supports(&profile["clip_binary_versions"]),
        catalog_schema_version: profile["catalog_schema_version"].as_u64().expect("catalog") as u32,
        config_version: profile["config_version"].as_u64().expect("config") as u32,
        ipc_version: profile["ipc_version"].as_u64().expect("ipc") as u32,
        features: strings(&profile["features"]),
        codecs: profile["codecs"]
            .as_array()
            .expect("codecs")
            .iter()
            .map(|c| codec(c.as_str().expect("codec")))
            .collect(),
        builtin_fonts: strings(&profile["builtin_fonts"]),
        package_font_supported: profile["package_font_supported"].as_bool().expect("font flag"),
        budgets: DeviceBudgets {
            max_total_asset_bytes: profile["budgets"]["max_total_asset_bytes"]
                .as_u64()
                .expect("asset budget"),
            max_grid_columns: profile["budgets"]["max_grid_columns"].as_u64().expect("grid budget"),
        },
        capabilities: profile["capabilities"]
            .as_object()
            .expect("capabilities")
            .iter()
            .map(|(name, state)| (capability(name), feed_state(state.as_str().expect("state"))))
            .collect::<BTreeMap<_, _>>(),
        preview_only_on_missing_interaction: profile["preview_only_on_missing_interaction"]
            .as_bool()
            .expect("preview flag"),
    }
}

fn decision_name(decision: &FallbackDecision) -> &'static str {
    match decision {
        FallbackDecision::NotOffered => "not-offered",
        FallbackDecision::ConsentRequired { .. } => "consent-required",
        FallbackDecision::ShowStatic { .. } => "show-static",
    }
}

/// Evaluates one library case. The manifest is the packed (closed) manifest; the scene, when
/// present, goes through the engine's own scene validator first, exactly as an importer would.
pub fn run_case(case: &Value) -> Value {
    let name = case["name"].as_str().unwrap_or("?");
    let manifest: Manifest = match serde_json::from_value(case["manifest"].clone()) {
        Ok(manifest) => manifest,
        Err(_) => return json!({"name": name, "result": "manifest-unparsable"}),
    };
    let (scene, scene_valid) = match case.get("scene").filter(|scene| !scene.is_null()) {
        None => (None, Value::Null),
        Some(scene) => {
            let bytes = serde_json::to_vec(scene).expect("scene bytes");
            match validate_scene(&bytes) {
                Ok(scene) => (Some(scene), json!(true)),
                Err(_) => (None, json!(false)),
            }
        }
    };
    let mut facts = PackageFacts::from_manifest(
        &manifest,
        scene.as_ref(),
        case["package_sha256"].as_str().unwrap_or(""),
    );
    facts.clip_binary_version = case["clip_binary_version"].as_str().map(str::to_owned);
    facts.fallback_validated = case["fallback_validated"].as_bool().unwrap_or(false);
    let trust = if case["trust"].as_str() == Some("verified") {
        Trust::Verified
    } else {
        Trust::Unverified
    };
    let host = host_profile(&case["profile"]);
    let report = evaluate_compatibility(&facts, &host, trust);
    let not_given = decide_fallback(&facts, &report, FallbackConsent::NotGiven);
    let given = decide_fallback(&facts, &report, FallbackConsent::Given);
    json!({
        "name": name,
        "result": "evaluated",
        "scene_valid": scene_valid,
        "stored": match report.stored {
            StoredValidity::Valid => "valid",
            StoredValidity::MetadataOnly => "metadata-only",
        },
        "activation": match report.activation {
            Activation::Live => "live",
            Activation::PreviewOnly => "preview-only",
            Activation::Blocked => "blocked",
        },
        "reasons": report.reason_codes(),
        "notes": report.notes.iter().map(|note| note.code()).collect::<Vec<_>>(),
        "clip_parser_invocable": report.clip_parser_invocable,
        "static_export_safe": report.static_export_safe,
        "fallback": {"not_given": decision_name(&not_given), "given": decision_name(&given)},
    })
}

/// Scene document versions the pinned validator accepts, probed with a minimal `solid` scene per
/// minor version (the same probe the engine's own host profile uses on later commits).
fn probed_scene_versions() -> Vec<String> {
    let mut accepted = Vec::new();
    for minor in 0..=MAX_PROBED_SCENE_MINOR {
        let document = format!(
            r##"{{"scene_version":"1.{minor}","seed":0,"nodes":[{{"id":"probe","kind":"solid","params":{{"color":"#000000ff"}}}}],"edges":[],"output":"probe","controls":[]}}"##
        );
        if validate_scene(document.as_bytes()).is_err() {
            break;
        }
        accepted.push(format!("1.{minor}"));
    }
    accepted
}

/// Registry facts of the engine this harness was built against.
pub fn registry() -> Value {
    let migration = MigrationRegistry::draft();
    let kinds: Vec<Value> = SCENE_NODE_DESCRIPTORS
        .iter()
        .chain(SCENE_EXTENSION_DESCRIPTORS.iter())
        .chain(program_descriptors().iter())
        .map(|d| {
            json!({"kind": d.kind, "scene_version": d.scene_version, "required_feature": d.required_feature})
        })
        .collect();
    let mut out = json!({
        "package_formats": migration.supported(VersionAxis::Format),
        "migration_scene_versions": migration.supported(VersionAxis::Scene),
        "clip_versions": migration.supported(VersionAxis::Clip),
        "probed_scene_versions": probed_scene_versions(),
        "node_kinds": kinds,
        "max_expanded_bytes": MAX_EXPANDED_BYTES,
        "program_feature": program_feature(),
        "desktop_live_profile": desktop_live_profile(),
    });
    out["engine_crate_version"] = json!(env!("ASCIIWALL_ENGINE_VERSION"));
    out
}

#[cfg(feature = "scene-program")]
fn program_descriptors() -> &'static [ascii_package::SceneNodeDescriptor] {
    &ascii_package::SCENE_PROGRAM_DESCRIPTORS
}

#[cfg(not(feature = "scene-program"))]
fn program_descriptors() -> &'static [ascii_package::SceneNodeDescriptor] {
    &[]
}

#[cfg(feature = "scene-program")]
fn program_feature() -> Value {
    json!(ascii_package::SCENE_PROGRAM_FEATURE)
}

#[cfg(not(feature = "scene-program"))]
fn program_feature() -> Value {
    Value::Null
}

/// The live desktop's own profile (`ascii_scene::engine_host_profile` with default host support)
/// on engine commits that have one; `null` where the engine defines no such profile.
#[cfg(feature = "engine-host-profile")]
fn desktop_live_profile() -> Value {
    let version = SemVer::parse(env!("ASCIIWALL_ENGINE_VERSION")).expect("engine version");
    let profile = ascii_scene::engine_host_profile(version, ascii_scene::HostSupport::default());
    let pairs = |list: &[FormatSupport]| -> Vec<[u32; 2]> {
        list.iter().map(|s| [s.major, s.max_minor]).collect()
    };
    json!({
        "app_version": profile.app_version.to_string(),
        "package_formats": pairs(&profile.package_formats),
        "scene_versions": pairs(&profile.scene_versions),
        "clip_binary_versions": pairs(&profile.clip_binary_versions),
        "catalog_schema_version": profile.catalog_schema_version,
        "config_version": profile.config_version,
        "ipc_version": profile.ipc_version,
        "features": profile.features,
        "codecs": profile.codecs.iter().map(|c| match c {
            CodecKind::ImageDecode => "image-decode",
            CodecKind::VideoDecode => "video-decode",
        }).collect::<Vec<_>>(),
        "builtin_fonts": profile.builtin_fonts,
        "package_font_supported": profile.package_font_supported,
        "budgets": {
            "max_total_asset_bytes": profile.budgets.max_total_asset_bytes,
            "max_grid_columns": profile.budgets.max_grid_columns,
        },
        "capabilities": profile
            .capabilities
            .iter()
            .map(|(c, state)| (capability_name(*c).to_owned(), json!(feed_state_name(*state))))
            .collect::<serde_json::Map<_, _>>(),
        "preview_only_on_missing_interaction": profile.preview_only_on_missing_interaction,
    })
}

#[cfg(not(feature = "engine-host-profile"))]
fn desktop_live_profile() -> Value {
    Value::Null
}
