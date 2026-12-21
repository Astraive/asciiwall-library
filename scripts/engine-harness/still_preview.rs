//! Library still-image preview harness for `source.kind: image` recipes (AST-021..AST-023).
//!
//! This file belongs to `Astraive/asciiwall-library`. `scripts/refresh-receipt.py` and
//! `scripts/measure-recipe.py` copy it, byte for byte, into a detached worktree of the reviewed
//! engine pin as `crates/ascii-render/examples/library_still_preview.rs` and build it with
//! `cargo build --release --locked`. It adds no dependency and no pixel algorithm of its own:
//! every step is a public API of the pinned engine crates.
//!
//! 1. The recipe's PNG is decoded by `ascii_media::decode_image` under explicit decode limits
//!    (the same strict PNG decoder hosts use: CRCs through `IEND`, bounded dimensions).
//! 2. The raster is converted by the stage-cached `ascii_convert::ConversionPipeline`, the
//!    pipeline the scene executor's `image-source` adapter uses, at a fixed pixel surface of
//!    exactly the preview grid (8 x 16 pixel cells). The recipe's registry-validated portable
//!    settings select the pinned engine options:
//!    * `grid.fit` = `contain` -> `FitMode::Contain`; `cover` -> `FitMode::CustomCrop` of the
//!      largest source rectangle with the surface's aspect, positioned by `grid.anchor-x` and
//!      `grid.anchor-y` (0 = left/top edge, 1 = right/bottom edge); `stretch` -> the whole
//!      source as a custom crop;
//!    * `conversion.matcher` = `density` | `structural` -> `MatcherMode::Density` | `Structural`;
//!    * `conversion.edge-strength` -> `EdgeSettings::gain` (the pinned engine bounds it to
//!      [0, 1]; larger values are refused, never clamped); `conversion.contrast` and
//!      `conversion.gamma` -> `AdjustmentSettings`;
//!    * `color.foreground` / `color.background` (opaque `#rrggbb`) -> the monochrome pair;
//!    * `charset.custom` -> the glyph repertoire (a subset of the source-generated cell font).
//! 3. The frame is rasterized by `ascii_render::rasterize_static` with the source-generated v2
//!    cell font (`support/cell_font.rs`, 8 x 16 pixel cells), exactly like `scene_preview`.
//!
//! `--present <frames>` replays the same request through the pipeline that many more times (a
//! host re-presenting an unchanged still): every replay must be a matched-cell cache hit with an
//! identical frame, which is what `measure-recipe.py` times.
//!
//! ```text
//! cargo run --release -p ascii-render --example library_still_preview -- --out <dir>
//!     --image <file.png> --layout wide|portrait|<columns>x<rows> [--name <stem>]
//!     [--fit contain|cover|stretch] [--anchor-x <0..1>] [--anchor-y <0..1>]
//!     [--matcher density|structural] [--edge <0..1>] [--contrast <0..4>] [--gamma <0.1..4>]
//!     [--foreground #rrggbb] [--background #rrggbb] [--charset <glyphs>] [--present <n>]
//! ```
//!
//! Every written file is printed as `<sha256>  <name>  <bytes> bytes`, followed by one
//! `frame <fnv64> cells=<n> nonblank=<n>` line describing the converted character frame and one
//! `pipeline decodes=<n> matches=<n> matched_hits=<n>` line.

#[allow(dead_code)]
#[path = "support/cell_font.rs"]
mod cell_font;

use std::error::Error;
use std::fs;
use std::io::Cursor;
use std::path::{Path, PathBuf};

use ascii_convert::{
    AdjustmentSettings, ConversionPipeline, ConversionSettings, CropRect, EdgeSettings,
    EncodedSrgb, FitMode, GlyphConfig, GlyphRepertoire, GlyphTable, GridSizing, LinearRgb,
    MatcherMode, NormalizedRasterResources, PipelineRequest, SamplingFilter, SamplingOptions,
    SourceKey, build_glyph_table, decode_srgb,
};
use ascii_core::{AsciiFrame, Budget, CancellationToken, FrameMetadata, GlyphTableId};
use ascii_media::{DecodeLimits, DecodeResources, decode_image};
use ascii_render::{ExportTarget, export, rasterize_static};
use sha2::{Digest, Sha256};

/// Layout name, grid columns and rows (8 x 16 pixel cells): 1600 x 896 and 544 x 1920 pixels.
const LAYOUTS: [(&str, u32, u32); 2] = [("wide", 200, 56), ("portrait", 68, 120)];
/// Largest grid the harness accepts in either dimension.
const MAX_DIMENSION: u32 = 1024;
/// Largest source side and encoded size the harness decodes (the library budget is stricter).
const MAX_SOURCE_SIDE: u32 = 8192;
const MAX_ENCODED_BYTES: u64 = 64 << 20;
/// Retained bytes of the conversion stage cache. The scene executor's raster adapter retains 64 MiB,
/// which covers its generator frames; a still keeps its normalized source plus the fitted, adjusted
/// and edge-emphasis stages at the full surface (16 bytes a pixel each), which at a 240 x 68 grid
/// (1920 x 1088 pixels) from a 1200 x 1200 source is about 125 MiB. 192 MiB bounds that with room
/// for the matched-cell cache; the measured peak working set is recorded per preset.
const PIPELINE_RETAINED_BYTES: u64 = 192 << 20;
/// Most replays `--present` accepts.
const MAX_PRESENT: u64 = 100_000;

#[derive(Clone, Copy, PartialEq)]
enum Fit {
    Contain,
    Cover,
    Stretch,
}

struct Options {
    out: PathBuf,
    image: PathBuf,
    layout: String,
    name: Option<String>,
    fit: Fit,
    anchor: (f64, f64),
    structural: bool,
    edge: f64,
    contrast: f64,
    gamma: f64,
    foreground: [u8; 3],
    background: [u8; 3],
    charset: Option<String>,
    present: u64,
}

fn parse() -> Result<Options, Box<dyn Error>> {
    let mut options = Options {
        out: PathBuf::new(),
        image: PathBuf::new(),
        layout: "wide".into(),
        name: None,
        fit: Fit::Contain,
        anchor: (0.5, 0.5),
        structural: false,
        edge: 0.0,
        contrast: 1.0,
        gamma: 1.0,
        foreground: [255, 255, 255],
        background: [0, 0, 0],
        charset: None,
        present: 0,
    };
    let mut args = std::env::args().skip(1);
    while let Some(flag) = args.next() {
        let mut value = || args.next().ok_or_else(|| format!("{flag} needs a value"));
        match flag.as_str() {
            "--out" => options.out = PathBuf::from(value()?),
            "--image" => options.image = PathBuf::from(value()?),
            "--layout" => options.layout = value()?,
            "--name" => options.name = Some(value()?),
            "--fit" => {
                options.fit = match value()?.as_str() {
                    "contain" => Fit::Contain,
                    "cover" => Fit::Cover,
                    "stretch" => Fit::Stretch,
                    other => return Err(format!("unknown --fit {other}").into()),
                }
            }
            "--anchor-x" => options.anchor.0 = unit(&value()?, "--anchor-x")?,
            "--anchor-y" => options.anchor.1 = unit(&value()?, "--anchor-y")?,
            "--matcher" => {
                options.structural = match value()?.as_str() {
                    "density" => false,
                    "structural" => true,
                    other => return Err(format!("unknown --matcher {other}").into()),
                }
            }
            "--edge" => options.edge = unit(&value()?, "--edge")?,
            "--contrast" => options.contrast = bounded(&value()?, "--contrast", 0.0, 4.0)?,
            "--gamma" => options.gamma = bounded(&value()?, "--gamma", 0.1, 4.0)?,
            "--foreground" => options.foreground = parse_rgb(&value()?)?,
            "--background" => options.background = parse_rgb(&value()?)?,
            "--charset" => options.charset = Some(value()?),
            "--present" => {
                options.present = value()?.parse()?;
                if options.present > MAX_PRESENT {
                    return Err(format!("--present must be at most {MAX_PRESENT}").into());
                }
            }
            _ => return Err(format!("unknown argument {flag}").into()),
        }
    }
    if options.out.as_os_str().is_empty() || options.image.as_os_str().is_empty() {
        return Err("--out <dir> and --image <file.png> are required".into());
    }
    if options.foreground == options.background {
        return Err("--foreground and --background must differ".into());
    }
    Ok(options)
}

fn bounded(text: &str, flag: &str, low: f64, high: f64) -> Result<f64, Box<dyn Error>> {
    let value: f64 = text.parse()?;
    if !value.is_finite() || !(low..=high).contains(&value) {
        return Err(format!("{flag} must be within {low}..={high}").into());
    }
    Ok(value)
}

fn unit(text: &str, flag: &str) -> Result<f64, Box<dyn Error>> {
    bounded(text, flag, 0.0, 1.0)
}

fn parse_rgb(text: &str) -> Result<[u8; 3], Box<dyn Error>> {
    let digits = text.strip_prefix('#').ok_or("colors are #rrggbb")?;
    if digits.len() != 6 || !digits.is_ascii() {
        return Err("colors are #rrggbb".into());
    }
    let channel = |index: usize| u8::from_str_radix(&digits[index..index + 2], 16);
    Ok([channel(0)?, channel(2)?, channel(4)?])
}

fn linear([red, green, blue]: [u8; 3]) -> Result<LinearRgb, Box<dyn Error>> {
    let unit = |value: u8| f64::from(value) / 255.0;
    let encoded = EncodedSrgb::new(unit(red), unit(green), unit(blue))
        .map_err(|error| format!("invalid sRGB color: {error:?}"))?;
    Ok(decode_srgb(encoded))
}

fn layout(text: &str) -> Result<(String, u32, u32), Box<dyn Error>> {
    if let Some((name, columns, rows)) = LAYOUTS.iter().find(|(name, _, _)| *name == text) {
        return Ok(((*name).to_owned(), *columns, *rows));
    }
    let (columns, rows) = text
        .split_once('x')
        .ok_or("--layout is wide, portrait or <columns>x<rows>")?;
    let (columns, rows): (u32, u32) = (columns.parse()?, rows.parse()?);
    if !(1..=MAX_DIMENSION).contains(&columns) || !(1..=MAX_DIMENSION).contains(&rows) {
        return Err(format!("grid dimensions must be within 1..={MAX_DIMENSION}").into());
    }
    Ok((format!("{columns}x{rows}"), columns, rows))
}

fn glyph_table(charset: Option<&str>) -> Result<GlyphTable, Box<dyn Error>> {
    let characters = charset.unwrap_or(cell_font::CELL_FONT_V2_CHARACTERS);
    if !characters.contains(' ') {
        return Err("the charset must contain a space".into());
    }
    if let Some(missing) = characters
        .chars()
        .find(|ch| !cell_font::CELL_FONT_V2_CHARACTERS.contains(*ch))
    {
        return Err(format!("{missing:?} is not in the source-generated cell font").into());
    }
    let repertoire = GlyphRepertoire::new(characters)?;
    // 13 px em: the 600-unit advance is 7.8 px inside an 8 x 16 cell with the baseline at 12 px.
    let geometry = GlyphConfig::new(13.0, 8, 16, 12)?;
    Ok(build_glyph_table(
        &cell_font::cell_font_v2(),
        &repertoire,
        &geometry,
        &Budget::new(16 << 20, 16 << 20, 16 << 20),
        &CancellationToken::new(),
    )?)
}

/// The sampling fit for `fit` on a `source` raster shown on a `surface` of pixels.
fn sampling(
    fit: Fit,
    anchor: (f64, f64),
    source: (u32, u32),
    surface: (u32, u32),
) -> Result<SamplingOptions, Box<dyn Error>> {
    let mode = match fit {
        Fit::Contain => FitMode::Contain,
        Fit::Stretch => FitMode::CustomCrop(CropRect::new(0.0, 0.0, 1.0, 1.0)?),
        Fit::Cover => {
            let source_aspect = f64::from(source.0) / f64::from(source.1);
            let surface_aspect = f64::from(surface.0) / f64::from(surface.1);
            // Normalized width and height of the largest source rectangle with the surface's aspect.
            let (width, height) = if source_aspect > surface_aspect {
                (surface_aspect / source_aspect, 1.0)
            } else {
                (1.0, source_aspect / surface_aspect)
            };
            let left = (1.0 - width) * anchor.0;
            let top = (1.0 - height) * anchor.1;
            FitMode::CustomCrop(CropRect::new(
                left,
                top,
                (left + width).min(1.0),
                (top + height).min(1.0),
            )?)
        }
    };
    Ok(SamplingOptions::new(mode, SamplingFilter::Box, None))
}

fn sha256(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn write(path: &Path, bytes: &[u8]) -> Result<(), Box<dyn Error>> {
    fs::write(path, bytes)?;
    println!(
        "{}  {}  {} bytes",
        sha256(bytes),
        path.file_name().unwrap_or_default().to_string_lossy(),
        bytes.len()
    );
    Ok(())
}

/// FNV-1a over every cell's glyph index and colors: the converted frame's identity.
fn fnv64(frame: &AsciiFrame) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for cell in frame.cells() {
        let glyph = cell.glyph().to_le_bytes();
        for byte in glyph
            .iter()
            .chain(cell.fg_srgba8().iter())
            .chain(cell.bg_srgba8().iter())
        {
            hash ^= u64::from(*byte);
            hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
        }
    }
    hash
}

fn main() -> Result<(), Box<dyn Error>> {
    let options = parse()?;
    fs::create_dir_all(&options.out)?;
    let (layout_name, columns, rows) = layout(&options.layout)?;
    let encoded = fs::read(&options.image)?;
    let table = glyph_table(options.charset.as_deref())?;
    println!("glyph-table {}", sha256(table.fingerprint()));
    let budget = Budget::new(256 << 20, 256 << 20, 1 << 32);
    let cancellation = CancellationToken::new();
    let limits = DecodeLimits::new(
        budget,
        DecodeResources::new(1, 256 << 20),
        MAX_SOURCE_SIDE,
        MAX_SOURCE_SIDE,
        MAX_ENCODED_BYTES,
        256 << 20,
    );
    let decoded = decode_image(&mut Cursor::new(encoded.as_slice()), &limits, &cancellation)?;
    let view = decoded.view();
    let source = (view.width(), view.height());
    let mut key = [0_u8; 32];
    key.copy_from_slice(&Sha256::digest(&encoded));
    let surface = (columns * table.cell_width(), rows * table.cell_height());
    let adjustments = AdjustmentSettings {
        exposure: 0.0,
        contrast: options.contrast,
        gamma: options.gamma,
        saturation: 1.0,
        edge: (options.edge > 0.0).then_some(EdgeSettings { gain: options.edge }),
    }
    .validate()
    .map_err(|error| format!("invalid adjustments: {error:?}"))?;
    let metadata = FrameMetadata::new(GlyphTableId::new(*table.fingerprint()), 0, 1, 0, 0);
    let settings = ConversionSettings::new(
        GridSizing::fixed_pixel_surface(surface.0, surface.1),
        metadata,
        &cancellation,
        linear(options.foreground)?,
        linear(options.background)?,
    )?
    .with_adjustments(adjustments)
    .map_err(|error| format!("invalid adjustments: {error:?}"))?
    .with_sampling(sampling(options.fit, options.anchor, source, surface)?);
    let matcher = if options.structural {
        MatcherMode::Structural
    } else {
        MatcherMode::Density
    };
    let request = PipelineRequest::new(SourceKey::new(key), settings, matcher);
    let mut pipeline = ConversionPipeline::new(
        NormalizedRasterResources::new(PIPELINE_RETAINED_BYTES),
        PIPELINE_RETAINED_BYTES,
    );
    let started = std::time::Instant::now();
    let frame = pipeline
        .convert(&request, &table, &budget, |_| {
            Ok::<_, ascii_core::Error>(view)
        })
        .map_err(|error| format!("conversion failed: {error:?}"))?
        .into_frame();
    if frame.size().columns() != columns || frame.size().rows() != rows {
        return Err("the converter produced a different grid".into());
    }
    let identity = fnv64(&frame);
    for _ in 0..options.present {
        let again = pipeline
            .convert(&request, &table, &budget, |_| {
                Ok::<_, ascii_core::Error>(view)
            })
            .map_err(|error| format!("conversion failed: {error:?}"))?;
        if fnv64(again.frame()) != identity {
            return Err("a replayed presentation produced a different frame".into());
        }
    }
    let stats = pipeline.stats();
    if stats.matches != 1 || stats.matched_hits != options.present {
        return Err("replays were not answered from the matched-cell cache".into());
    }
    eprintln!(
        "{layout_name} {columns}x{rows} from {}x{}: converted in {:.1} ms",
        source.0,
        source.1,
        started.elapsed().as_secs_f64() * 1_000.0
    );
    let stem = options.name.clone().unwrap_or_else(|| {
        let image_stem = options
            .image
            .file_stem()
            .and_then(|stem| stem.to_str())
            .unwrap_or("image");
        format!("{image_stem}-{layout_name}")
    });
    let text = export(&frame, &table, ExportTarget::Text, &budget, &cancellation)?;
    write(&options.out.join(format!("{stem}.txt")), text.bytes())?;
    let raster = rasterize_static(&frame, &table, &budget, &cancellation)?;
    let mut png = Vec::new();
    raster.write_png(&mut png, &cancellation)?;
    write(&options.out.join(format!("{stem}.png")), &png)?;
    let space = table
        .glyphs()
        .iter()
        .position(|glyph| glyph.character() == ' ');
    let nonblank = frame
        .cells()
        .iter()
        .filter(|cell| space != usize::try_from(cell.glyph()).ok())
        .count();
    println!(
        "frame {identity:016x} cells={} nonblank={nonblank}",
        frame.cells().len()
    );
    println!(
        "pipeline decodes={} matches={} matched_hits={}",
        stats.decodes, stats.matches, stats.matched_hits
    );
    Ok(())
}
