# macOS app icons — changes & golden template

macOS does not shrink an app icon's dark plate to match system guidelines. An icon drawn on the Synth family
plate (`896 × 896` on a `1024 × 1024` canvas, 87.5% wide) renders roughly **9% larger** than neighbouring apps in
the Dock, Finder and Launchpad, which follow Apple's `824 × 824` icon grid (80.5% wide).

Canonical copy: `synthet/synth-brand` `docs/MACOS_ICONS.md` (commit `0d0bff3`).

## 1. Specification (Apple grid vs. Synth family plate)

All values come from [`../scripts/tokens.json`](../scripts/tokens.json) and
[`family-spec.md`](family-spec.md).

| Surface | Canvas | Plate inset (`x`, `y`) | Plate size | Corner radius (`rx`) | Glyph transform | Shadow |
|---|---|---|---|---|---|---|
| Family (Windows, Linux, web) | `1024` | `64` | `896` (87.5%) | `184` | none (`224..800` safe box) | none |
| **macOS (64–1024 px)** | `1024` | **`100`** | **`824`** (80.5%) | **`185`** | `translate(41.143 41.143) scale(0.919643)` | **none** |
| **macOS (32 px)** | `1024` | **`96`** | **`832`** (26 px at 32 px) | **`187`** | none (stays on 32-unit whole-pixel grid) | **none** |

Design notes:

- **Scale factor:** `824 / 896 = 0.919642857…` (`0.919643`), centred at `512 × (1 − 824/896) = 41.142857…` (`41.143`).
- **No 16 px `.icns` frame:** `render_icons.py --macos` writes `[32, 64, 128, 256, 512, 1024]`. The hand-tuned 16 px
  family mark has no room on the smaller tile; macOS scales down cleanly from 32 px.
- **Flat plate by design:** Synth icons have no drop shadow, rim, bevel or plate gradient. Third-party apps often
  bake a soft shadow into their PNG/ICNS; Synth apps omit it deliberately per [`family-spec.md`](family-spec.md).

## 2. Fleet rollout record (Dec 2026)

| Product | Repository | Fix commit / PR | Merged (UTC) | What changed |
|---|---|---|---|---|
| **Synth Brand** (renderer & rules) | `synthet/synth-brand` | `af1dcf5` (PR #7) | 2026-12-22 22:29 | Added `macos` tokens, `render_icons.py --macos` (`macos/app.icns`, `512.png`, `1024.png`) and `check_macos_tile` verification |
| **Synth Term** (*Synth Warp* bundle) | `synthet/synth-term` | `ad2fd09` (PR #42) | 2026-12-22 23:26 | Added `assets/branding/synth-term/synth-term-macos.svg`, rendered `app/channels/oss/icon/macos/512x512{,@2x}.png`, wired `app/Cargo.toml` `[package.metadata.bundle.bin.warp-oss]` and `apply_branding_icons.py --check` |
| **Synth Code** | `synthet/synth-code` | `f87852a` / `251daf8` (PR #27) | 2026-12-23 00:15 | Updated `assets/branding/jetbrains-darcula-concepts/zed-macos.svg` to the 824 px plate and regenerated `crates/zed/resources/app-icon*{,@2x}.png` for all four channels (`stable`, `preview`, `nightly`, `dev`) |
| **Synth Mux** | `synthet/herdr-app` | `4d8797b` (PR #6) | 2026-12-23 01:06 | Added `assets/icons/synth-mux-macos.svg` and regenerated `assets/icons/SynthMux.icns` (32–1024 px frames verified on Apple's grid) |

Apps rendered directly with `render_icons.py --macos` already ship with the 824 px tile.

## 3. Golden template for macOS app icons

### 3.1 Choose the master layout

1. **Preferred — standard Synth projects (single source of truth):**
   Keep only the three family masters (`mark.svg`, `mark-32.svg`, `mark-16.svg` on the 896 px plate) and let
   `scripts/render_icons.py --macos` generate `macos/app.icns`, `macos/512.png` and `macos/1024.png`:

   ```sh
   uv run --with pillow python <skill-dir>/scripts/render_icons.py --masters <dir> --out <out-dir> --macos
   uv run --with pillow python <skill-dir>/scripts/render_icons.py --check <out-dir>
   ```

2. **Forks / repos with a repo-local icon script:**
   Start from the golden SVG templates in [`../templates/`](../templates/):
   - [`../templates/mark-macos-1024.svg`](../templates/mark-macos-1024.svg) — 64–1024 px renders
   - [`../templates/mark-macos-32.svg`](../templates/mark-macos-32.svg) — 32 px render (whole-pixel plate, unscaled glyph)

   Paste the exact `<path>` elements from `mark.svg` inside `<g id="glyph" transform="translate(41.143 41.143) scale(0.919643)" fill="url(#silver)">`
   without scaling coordinates by hand.

### 3.2 Packaging wiring templates

#### Rust (`cargo-bundle`)

```toml
[package.metadata.bundle]
name = "Synth Example"
identifier = "io.github.synthet.example"
icon = ["assets/icons/macos/1024.png", "assets/icons/macos/512.png"]
```

#### Direct `.app` assembly script

```sh
cp assets/icons/macos/app.icns "$app/Contents/Resources/AppIcon.icns"
```

```xml
<key>CFBundleIconFile</key>
<string>AppIcon</string>
```

#### Electron (`electron-builder`)

```json
{
  "mac": { "icon": "assets/icons/macos/app.icns" },
  "win": { "icon": "assets/icons/app.ico" },
  "linux": { "icon": "assets/icons/png/512.png" }
}
```

## 4. Verification gate

- `scripts/render_icons.py --check <out-dir>` checks tile bounds (`824 × 824` at 1024 px, `412 × 412` at 512 px,
  `26 × 26` at 32 px) and transparent surround on every PNG and `.icns` frame.
- Repo-local icon scripts must also measure the alpha bounding box, because checking only for a transparent edge
  passes the 896 px family tile.

## 5. Replacing icons in already-installed macOS apps

1. Close the app if it is running.
2. Back up the current `.icns` referenced by `CFBundleIconFile` outside the `.app` bundle.
3. Copy the verified 824 px `.icns` into `$app/Contents/Resources/<icon_name>`.
4. Re-sign (`codesign --force --preserve-metadata=entitlements --sign - "$app"`, or drop `--preserve-metadata=entitlements`
   when the app has no entitlements) and verify with `codesign --verify --deep --strict "$app"`.
5. Refresh icon caches: `touch "$app"`, `lsregister -f "$app"`, and `killall Dock`.

Re-signing can trigger macOS TCC permission re-prompts (Accessibility, Screen Recording, Microphone, Automation).
