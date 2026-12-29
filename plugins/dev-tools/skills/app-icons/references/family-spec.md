# Icon family (Synth app icons)

One visual family for every app, tool and web UI in the fleet. It is the family shipped by the
Synth desktop apps (`synthet/synth-code`, `synthet/synth-term`, `synthet/herdr-app`). Templates, tokens,
project masters and the renderer live in this skill's `templates/` and `scripts/` (canonical copy:
`synthet/synth-brand` `icons/`, synced at `0d0bff3`). macOS grid rules, rollout history and the golden
template live in [`macos-icons.md`](macos-icons.md).

## Rules

| Element | Rule |
|---|---|
| Canvas | 1024 x 1024 vector master |
| Plate | flat `#101014` rounded square: x/y 64, size 896, radius 184. No gradient, rim, bevel or shadow |
| macOS plate | macOS app icons use Apple's grid: x/y 100, size 824, radius 185, with the mark scaled by 824/896 around the centre. At 32 px the plate is x/y 96, size 832, radius 187 (whole pixels) and the mark is not scaled. Standard masters keep the family plate and `render_icons.py --macos` makes the change; forks with repo-local scripts use the golden templates `templates/mark-macos-1024.svg` and `mark-macos-32.svg` (see [`macos-icons.md`](macos-icons.md)) |
| Surround | transparent outside the plate at every size (no black frame on the Windows desktop) |
| Mark | one idea in silver: gradient `#F8FAFC` to `#C3CFDC` to `#A9B7C6` (x2 0.65, y2 1) on the master, flat `#A9B7C6` on small masters |
| Safe box | `mark.svg`: mark inside x/y 224..800. The small masters have their own limit: x/y 192..832 for `mark-32.svg` and `mark-16.svg` (see Small sizes and 24 px) |
| Distinctness | every mark is recognisable in grayscale at 16, 24 and 32 px; colour is never the differentiator, and neither is direction: a mirrored or turned copy of another mark is the same mark |
| Variants | release channels share plate and mark; only the glyph tint differs (preview `#6897BB`, nightly `#9876AA`, dev `#CC7832`) |
| Front-end tint | a second front end of the same app (a terminal UI beside the GUI) uses the same plate and mark with the glyph in `#6A8759` (Darcula green, `frontend_tint` in `tokens.json`), so the two shortcuts differ by colour. The grayscale rule still holds: the mark itself is shared. Example: a terminal program beside its GUI (`render_icons.py --tint #6A8759`) |
| Small sizes | hand-simplified `mark-32.svg` (bars >= 96 units, 32-unit grid) and `mark-16.svg` (bars >= 128 units, 64-unit grid). At 16 px the safe-box edges 224 and 800 fall on half pixels (3.5 and 12.5 px), so 16 px edges sit on 256..768 or 192..832; at 16 px keep only the element that tells the mark apart |
| 24 px | the 32 px master shown pixel for pixel: the renderer crops the view to 128..896 and draws the plate at x/y 160, size 704, radius 144 (`frame_24` in `tokens.json`). Scaling it to 24 px would put every edge between two pixels. So the one limit for `mark-32.svg` is x/y 192..832, not the 224..800 of `mark.svg`; `lint_icons.py` in synth-brand checks it |
| Rendering | rasterise each size directly from the vector (never downscale from 1024) |
| Third-party marks | never copy or imitate another product's logo; draw the project's own idea |

## Fleet marks

| App | Project | Mark | Masters |
|---|---|---|---|
| Synth Photo | synth-photo (image-scoring hub) | six-blade aperture; a four-blade iris at 16 px | [`icons/projects/vexlum-scoring`](https://github.com/synthet/synth-brand/tree/main/icons/projects/vexlum-scoring) |
| Synth Photo Engine | synth-photo-engine (was image-scoring-pipeline) | eight-tooth gear with a round hole | [`icons/projects/synth-photo-engine`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synth-photo-engine) |
| Synth Photo Gallery | synth-photo-gallery (was image-scoring-gallery) | masonry photo grid: one tall tile beside two square tiles | [`icons/projects/driftara-gallery`](https://github.com/synthet/synth-brand/tree/main/icons/projects/driftara-gallery) |
| Synth Video Gallery | synth-video-gallery (was video-gallery) | video frame with a play triangle; the triangle alone at 16 px | [`icons/projects/driftara-video`](https://github.com/synthet/synth-brand/tree/main/icons/projects/driftara-video) |
| Synth Agent Quotas | synth-agent-quotas (was ai-quotas) | 270° gauge ring with a centre dot | [`icons/projects/ai-quotas`](https://github.com/synthet/synth-brand/tree/main/icons/projects/ai-quotas) |
| Synth Photo Labeler | synth-photo-labeler (was image-scoring-mobile) | label tag with a punched hole | [`icons/projects/vexlum-mobile`](https://github.com/synthet/synth-brand/tree/main/icons/projects/vexlum-mobile) |
| Synth Photo Vision | synth-photo-vision (was image-scoring-model) | almond eye with a pupil | [`icons/projects/eye-quality-model`](https://github.com/synthet/synth-brand/tree/main/icons/projects/eye-quality-model) |
| Synth Photo Design | synth-photo-design (was image-scoring-ui) | three stepped bars | [`icons/projects/design-tokens`](https://github.com/synthet/synth-brand/tree/main/icons/projects/design-tokens) |
| Agent SDLC | agent-sdlc | three chevrons; two at 16 px | [`icons/projects/agent-sdlc`](https://github.com/synthet/synth-brand/tree/main/icons/projects/agent-sdlc) |
| BirdWeather Bot | birdweather-telegram-bot | chat bubble with a gull cut out (bot sub-family); the bubble alone at 16 px | [`icons/projects/birdweather-telegram-bot`](https://github.com/synthet/synth-brand/tree/main/icons/projects/birdweather-telegram-bot) |
| Synth Agent Remote | synth-agent-remote (was cursor-telegram-bot) | chat bubble with a `>_` prompt (bot sub-family); at 16 px the bubble keeps the prompt cut out | [`icons/projects/cursor-telegram-bot`](https://github.com/synthet/synth-brand/tree/main/icons/projects/cursor-telegram-bot) |
| Hetzner MCP | hetzner-mcp | two-unit server rack | [`icons/projects/hetzner-mcp`](https://github.com/synthet/synth-brand/tree/main/icons/projects/hetzner-mcp) |
| Jev MCP | jev-mcp | balance scales: Jev weighs the evidence and returns a judgment | [`icons/projects/jev-mcp`](https://github.com/synthet/synth-brand/tree/main/icons/projects/jev-mcp) |
| Lightroom Classic MCP | lightroom-classic-mcp | three sliders with offset knobs | [`icons/projects/lightroom-mcp`](https://github.com/synthet/synth-brand/tree/main/icons/projects/lightroom-mcp) |
| Lightroom Settings | lightroom-settings | five-point star | [`icons/projects/lightroom-settings`](https://github.com/synthet/synth-brand/tree/main/icons/projects/lightroom-settings) |
| NWN Modules | nwn-modules | crenellated tower with a door | [`icons/projects/nwn-modules`](https://github.com/synthet/synth-brand/tree/main/icons/projects/nwn-modules) |
| Project Twelve | project-twelve | pickaxe | [`icons/projects/project-twelve`](https://github.com/synthet/synth-brand/tree/main/icons/projects/project-twelve) |
| Sharp Image Scoring | sharp-image-scoring | photo frame with a peak | [`icons/projects/sharp-image-scoring`](https://github.com/synthet/synth-brand/tree/main/icons/projects/sharp-image-scoring) |
| Synth Agent Mail | synth-agent-mail (was synthet-agent-mailbox) | envelope | [`icons/projects/synthet-agent-mailbox`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synthet-agent-mailbox) |
| Synth Agent Swarm | synth-agent-swarm (was synthet-agent-swarm) | three linked nodes | [`icons/projects/synthet-agent-swarm`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synthet-agent-swarm) |
| Synth Agent Framework | synth-agent-framework (was synthet-code-framework) | curly braces | [`icons/projects/synthet-code-framework`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synthet-code-framework) |
| Synth Agent Wiki | synth-agent-wiki (was llm-wiki) | open book | [`icons/projects/synthet-llm-wiki`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synthet-llm-wiki) |
| USB Switch | usb-switch | two opposing arrows | [`icons/projects/usb-switch`](https://github.com/synthet/synth-brand/tree/main/icons/projects/usb-switch) |
| Synth Sync | synth-sync | two folded arrows forming an S, split by a diagonal break | [`icons/projects/synth-sync`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synth-sync) |
| Synth Agent Flow | synth-agent-flow | ticket with notched sides and a forward arrow cut out | [`icons/projects/agent-flow`](https://github.com/synthet/synth-brand/tree/main/icons/projects/agent-flow) |
| Synth Term Remote | synth-term-remote | phone with a terminal chevron cut out | [`icons/projects/synth-remote`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synth-remote) |
| WinGui MCP | win-gui-mcp | window with a pointer | [`icons/projects/win-gui-mcp`](https://github.com/synthet/synth-brand/tree/main/icons/projects/win-gui-mcp) |
| Synth Agent SSH | synth-agent-ssh | key | [`icons/projects/synth-agent-ssh`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synth-agent-ssh) |
| Synth Home | synthet.github.io | house with a door | [`icons/projects/synth-home`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synth-home) |
| Everypixel MCP | everypixel-mcp | viewfinder corners around one pixel | [`icons/projects/everypixel-mcp`](https://github.com/synthet/synth-brand/tree/main/icons/projects/everypixel-mcp) |
| Lightroom Desktop MCP | lightroom-mcp | cloud with a slider cut through it; cloud only at 16 px | [`icons/projects/lightroom-desktop-mcp`](https://github.com/synthet/synth-brand/tree/main/icons/projects/lightroom-desktop-mcp) |
| JPG2DNG | jpg2dng | film frame with sprocket holes | [`icons/projects/jpg2dng`](https://github.com/synthet/synth-brand/tree/main/icons/projects/jpg2dng) |
| Olden Era Templates | heroes-olden-era-templates | folded map of three panels | [`icons/projects/heroes-olden-era-templates`](https://github.com/synthet/synth-brand/tree/main/icons/projects/heroes-olden-era-templates) |
| Synth Brand | synth-brand | pen nib with a collar and a slit | [`icons/projects/synth-brand`](https://github.com/synthet/synth-brand/tree/main/icons/projects/synth-brand) |
| Synth Code | synth-code (fork of Zed) | window frame with a `</>` code sign | in that repository (reference implementation) |
| Synth Term | synth-term (fork of Warp) | window frame with a `>_` prompt | in that repository (reference implementation) |
| Synth Mux | herdr-app (fork of Herdr) | three strands joining into one | in that repository |

Sub-brands share a base shape and differ by an inner glyph (the bots: BirdWeather Bot and Synth Agent Remote). The photo products no longer use letter monograms (the Vexlum V and the
Driftara D are retired); their folders keep the old names so that paths in other repos still resolve.

## Outputs and where they go

`python scripts/render_icons.py --masters <dir> --out <dir>` writes, and verifies:

| File | Use |
|---|---|
| `app.ico` (16-128 BMP32 + 256 PNG) | Windows shortcuts, Electron `icon` on Windows, installers |
| `favicon.ico` (16/32/48) | `<link rel="icon">`, Gradio `favicon_path`, FastAPI static favicon |
| `favicon.svg` (32 px master) | Optional, **not linked**: browsers prefer an SVG favicon and would scale the 32 px master into 16 px tabs instead of using the hand-tuned 16 px frame of `favicon.ico` |
| `apple-touch-icon.png` (180) | `<link rel="apple-touch-icon">` |
| `icon-192.png`, `icon-512.png` | web manifest `icons` |
| `macos/app.icns`, `macos/512.png`, `macos/1024.png` (with `--macos`) | macOS app bundles. The family tile looks larger than its neighbours in the Dock, so don't use `png/` for these |
| `png/<size>.png` (16-1024) | Electron Linux icon sources, Expo `icon` (1024), README headers, About windows |

Wiring by surface:

- **Web / Vite / Electron renderer:** copy `favicon.ico` and `apple-touch-icon.png` into the public folder and link
  `favicon.ico` from `index.html` (`<link rel="icon" href="/favicon.ico" sizes="16x16 32x32 48x48">`). Don't link
  `favicon.svg`: a linked SVG wins over the ICO, and tabs then show the 32 px master scaled down.
- **Gradio / FastAPI:** pass `favicon_path` to `launch()` or serve `favicon.ico` from the static route.
- **Electron main:** `new BrowserWindow({ icon })` with `app.ico` on Windows and `png/512.png` on Linux; point the
  builder config (`win.icon`, `linux.icon`) at the same files, and `mac.icon` at `macos/app.icns`.
- **macOS app bundles:** run with `--macos`. Copy `macos/app.icns` into the bundle, or give `cargo bundle` the two
  PNGs. The `.icns` has no 16 px frame, because the 16 px mark has no room on the smaller tile; macOS scales one down.
  Full wiring templates, verification checks and installed-app replacement steps are in [`macos-icons.md`](macos-icons.md).
- **Expo:** run with `--expo` to also write `expo/`: `icon.png` (1024, opaque full-bleed plate; iOS masks it),
  `adaptive-foreground.png` (mark only on transparent, for `android.adaptiveIcon.foregroundImage`),
  `monochrome.png` (white mark, for `monochromeImage`), `splash-icon.png` (plated icon) and `favicon.png` (48).
  Set `android.adaptiveIcon.backgroundColor` to `#101014`.
- **Windows desktop shortcuts:** `IconLocation` = an installed copy of `app.ico` outside any git checkout (for
  example `%LOCALAPPDATA%\SynthIcons\<project>.ico`), so branch switches cannot remove it.

## Checks

`scripts/render_icons.py --check <out>` probes all four corners and edge midpoints of every PNG and ICO frame for the
transparent surround, confirms the ICO frame sizes, and that sub-256 frames are BMP32 and the 256 frame is PNG. When the output has a
`macos/` folder, it also checks the `.icns` sizes and that every frame uses the macOS tile, not the family one.

`lint_icons.py`, which is only in synth-brand, checks the masters themselves for legibility at small sizes: coordinates in `mark-16.svg` off the 64-unit
grid, `mark-32.svg` glyphs outside x/y 192..832 or with straight edges off the 32-unit grid, the share of blurred (partly covered) glyph pixels at 16 px, and pairs of marks whose glyphs overlap too much
at 16, 24 or 32 px, also when one is mirrored. `--extra` compares with marks kept in other repos. The overlap ranks
pairs for a look at the real sizes; it does not replace the look. Marks that broke the 32 px rules before the check existed are listed
by name in the script and reported as accepted. It only reports by default; `--strict` exits 1 when anything else is flagged.

```
uv run --with pillow python icons/lint_icons.py [--strict] [--json report.json] [--extra <dir> ...]
```