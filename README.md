# Splat Trails

**An experiment in running a single-image Gaussian-splat model on every frame of a video.** Apple's [SHARP](https://github.com/apple/ml-sharp) turns one photo into about a million 3D Gaussians. This project asks what happens if you feed it each frame of a locked-off clip and stack the results in time: can the frames be made steady enough to read as one 3D scene, with people walking through it as trails of repeated figures?

They can, once you correct one number per frame. This repo holds what we measured and the tool we built to do it.

_Inspired by the 4D photography and spacetime visualization work of Nils Vilnis (@vinils)._

_https://www.instagram.com/vinils/_

![People crossing a street, drawn as a trail of repeated Gaussian-splat figures in white fog](docs/hero.jpg)

| Swing the camera | Drop the background |
|---|---|
| ![The same trail seen from 25° to the side](docs/swing.jpg) | ![Only the trails of people and their reflections, floating in white](docs/nobg.jpg) |

**[See it live: Portland crosswalk](https://lindsaydigital.github.io/splat-trails/examples/portland-crosswalk/)** (drag to orbit; ☰ for the controls). It was made with this tool from a 19-second iPhone clip. The files are in [`examples/portland-crosswalk`](examples/portland-crosswalk). To open them locally, run `python3 -m http.server -d examples`, then go to http://localhost:8000/portland-crosswalk/ (browsers won't load them straight from disk).

> **Model licence.** SHARP's weights are licensed by Apple for **research purposes only**: *"non-commercial scientific research and academic development activities … with the sole intent to advance scientific knowledge and research."* That is narrower than "non-commercial": personal or artistic use that isn't research falls outside it. The weights are not included here; the app downloads them from Apple after you accept [Apple's terms](https://github.com/apple/ml-sharp/blob/main/LICENSE_MODEL). Check that your use qualifies. See [Licences](#licences).

---

## What we found

SHARP is built for single photos, so nothing ties one frame's output to the next. We tested it on a synthetic street scene with known geometry (a rendered walker, so every number has a ground truth) and then on real footage.

**1. Most of the frame-to-frame wobble is one number.** On static pixels, SHARP's depth varied by 3.2% of distance from frame to frame (16 cm at under 6 m, 59 cm at 20 m). About **92% of that is a single global scale per frame**, and it follows how much of the frame the walker fills (correlation 0.80). SHARP is re-guessing the size of the whole scene each time.

**2. Dividing it out needs no ground truth.** Take the median of each frame's depth over pixels that match the empty background, relative to a reference, and divide. The remaining wobble drops to **1.3 cm under 6 m** and 4.4 cm at 10–17 m. Scaling about the camera leaves the camera's own view unchanged. On the real clip the per-frame scale moved by about ±3%.

**3. The walker lands in the right place.** Against ground truth, the walker's reconstructed path had a median error of **4.22 m raw**, all of it along the line of sight. With the scale fix plus one absolute scale it was **0.32 m**, most of which is the difference between the visible front surface and the body's centre.

**4. SHARP's depth is consistently short.** On the synthetic scene depth came out at 0.69× true, nearly uniform from near to far. With nobody in frame it put the street a further ~30% closer. The relative shape is good; the absolute scale is not.

**5. People still wobble a little, and it decides draw order.** A person's depth jumps by 2.4 cm (median) to 7 cm (90th percentile) between consecutive frames. That's more than people move toward the camera between trail samples, so neighbouring samples interleave at random. Anchoring each person to the ground around their feet didn't help (90th percentile 7.3 → 7.2 cm). What works in the viewer is to slide each sample along the *viewer's* line of sight by its age: draw order changes, and nothing moves on screen from any angle.

**6. The second layer is mostly a copy.** SHARP outputs two layers of 768 × 768 Gaussians. 95% of the second layer sits within 2% of the first layer's depth. Dropping those duplicates and folding their opacity into the front layer halves the size with no visible change.

**Open questions**
- Whether a depth model with a permissive licence gets close enough to SHARP's look to replace it. The pipeline mostly needs per-pixel depth and colour; the scale fix, matte, thinning and stacking are ours.
- How to steady people's depth without a body model.
- How far the scale fix holds when the camera moves.

---

## Quick start: the Mac app

For a Mac with Apple Silicon (M1 or later), macOS 13 or later. No Terminal, Python or Homebrew needed.

1. Download the latest **SplatTrails-<version>-macOS-arm64.dmg** from [Releases](https://github.com/lindsaydigital/splat-trails/releases), open it, and drag **Splat Trails** into Applications.
2. Open it. The first time, it downloads the libraries it runs on (PyTorch, Apple's SHARP code, ffmpeg; about 175 MB, 2–3 minutes) and shows the progress in your browser. After that it opens straight away.
3. The app runs in your browser. A small window and the Dock icon stay open while it runs; **Quit** stops it.
4. Before your first build it asks you to accept Apple's licence for SHARP's model, then downloads the model (2.8 GB, once).

Everything it installs goes in `~/Library/Application Support/Splat Trails` (about 1 GB, plus the model in `~/.cache/torch`); your projects go in `~/SplatTrails`. To remove it, delete the app and those folders.

## Quick start: from source

For Linux and Windows machines with an NVIDIA GPU, or to work on the code. You need:
- a Mac with Apple Silicon (M1 or later), or a Linux/Windows machine with an NVIDIA GPU
- Python 3.10 or later
- [ffmpeg](https://ffmpeg.org)
- about 3 GB of disk for the model, plus about 40 MB per frame of video while you work

```bash
brew install ffmpeg                      # macOS; use your package manager elsewhere
git clone https://github.com/lindsaydigital/splat-trails.git
cd splat-trails
python3 -m venv .venv && source .venv/bin/activate
pip install -e .                         # installs PyTorch and Apple's SHARP code
splat-trails                             # opens the app in your browser
```

Only tested on an M1 Max Mac. On NVIDIA machines SHARP runs on CUDA; reports welcome.

## Using the app

![The app: video section with metadata, filmstrip and in/out points](docs/app_top.jpg)

1. **Video.** Create a project and drop in a clip. The app reads its length, size, frame rate and, from [Blackmagic Camera](https://www.blackmagicdesign.com/products/blackmagiccamera) or iPhone metadata, the lens. Set the in and out points on the filmstrip.
2. **Settings.** Everything that has to be decided before conversion, each with a note in the app. Live estimates show the frame count, SHARP time, disk use, splats per frame and download size. **Preview the people matte** extracts the frames (seconds) and shows what will be kept, so you can tune it before the long step.
3. **Build.** Runs the six stages with progress and time left. You can stop and resume. Change a setting later and only the stages after it rerun: a new splat density takes seconds, not another SHARP pass.
4. **Trail.** The result in the viewer. Tune the look with the sliders, press **Save this look as the default**, then **Download for hosting** for a zip of a static site (any web host: GitHub Pages, Netlify, your own server).

![Settings: sampling, lens, people matte with preview, and splat density](docs/app_settings.jpg)

Projects live in `~/SplatTrails/<name>/` (change it with `--workspace`). To open the app from a tablet on the same network, run `splat-trails app --host 0.0.0.0` and visit the Mac's address.

### Shooting tips

Most of the result is decided when you shoot.

- **Lock everything.** Use a tripod, and turn off stabilization. Lock exposure, focus and white balance. On iPhone the free Blackmagic Camera app does this and records the lens in the file. Turn off HDR video and use the 1× lens.
- **Have people cross the frame**, or walk on a diagonal. If they walk straight at the lens, the trail is seen end-on.
- **Overcast light, nothing close to the lens, little wind.** Moving shadows, branches and flags all count as "moving".
- **Leave the street empty some of the time.** The empty background is the per-pixel median, so each spot needs to be empty for more than half the clip.
- **Keep it short: 10–30 s.** SHARP takes about 6 s per frame on an M1 Max; 15 fps × 19 s = 285 frames ≈ 30 min.

### Settings

| Setting | Default | What it does |
|---|---|---|
| In / out | whole clip | The part of the video to use. |
| Frames per second | 15 | Frames taken from the video. Each one goes through SHARP. |
| Frame width | 1920 | Width of the frames given to SHARP. It works at 1536 × 1536 inside, so more adds little. |
| Focal length | from metadata, else 24 | 35 mm-equivalent lens. **Measured as** chooses iPhone (4:3 photo diagonal) or full-frame width (36 mm). A wrong value bends the depth. |
| Sensitivity | 25 | Colour difference from the empty background that counts as moving. Raise it for wind or noise. |
| Smallest blob | 0.04% | Moving areas smaller than this are dropped (leaves, flicker). |
| Ignore bright sky | 170 | Bright background in the top 45% is never "moving", so sky flickering through branches isn't kept. 0 turns it off. |
| Density | Painterly (every 3rd cell) | Fine keeps every 2nd cell of SHARP's grid, Painterly every 3rd, Loose every 4th, Sparse every 5th. |
| Splat size | 1.2× | Splat size relative to the gaps between kept cells. 1.0 just closes them. |
| Back layer | Auto | Auto keeps only real back sides (finding 6); All doubles the splats; None keeps the front only. |
| Empty background | on | Adds the empty street as one splat behind the trails. |

### The viewer

The exported page is a static [Spark](https://sparkjs.dev) / three.js viewer. It preloads every frame, then plays.

- **Playhead, trail length, sample gap.** Which moment, how much of the past is shown, and how often a frame is drawn.
- **Front alpha, peak position, peak alpha, tail curve.** The opacity envelope from newest to oldest.
- **Stack order.** The draw-order fix from finding 5.
- **Background alpha.** Fade the empty street, or drop it to leave only the trails.
- **White fog.** Fog start and depth.
- **Mouse:** drag to orbit, scroll to zoom. **Touch:** one finger orbits, pinch zooms, double-tap returns to the original camera.

## Command line

```bash
splat-trails                                    # the app (same as `splat-trails app`)
splat-trails build clip.mov --name crosswalk --start 4 --end 23 --fps 15
splat-trails accept-license                     # read and accept Apple's model terms
```

### Building the Mac app

```bash
macos/build_app.sh        # -> build/Splat Trails.app and dist/SplatTrails-<version>-macOS-arm64.dmg
```

It needs Xcode's command line tools. The app is a small Swift launcher ([`macos/Launcher.swift`](macos/Launcher.swift)), a standalone Python from [python-build-standalone](https://github.com/astral-sh/python-build-standalone), and this package. It doesn't contain PyTorch, SHARP or the model: on first launch [`splat_trails/bootstrap.py`](splat_trails/bootstrap.py) installs the pinned versions in [`app_requirements.txt`](splat_trails/app_requirements.txt). Without signing, the app is ad-hoc signed: fine on your own Mac, but other Macs will ask for **System Settings › Privacy & Security › Open Anyway** the first time.

To make a release others can open without warnings, bump `__version__` in `splat_trails/__init__.py`, commit, and run `macos/release.sh`. It checks everything is ready, then builds, signs with the Developer ID certificate, has Apple notarize it, verifies the result the way another Mac would, and tags the commit. `macos/release.sh --check` runs just the checks. Forks: set `DEVELOPER_ID` and `NOTARY_PROFILE` to your own.

## How it works

```
video ──ffmpeg──▶ frames ──SHARP──▶ ~1.2M Gaussians per frame ──┐
          └── per-pixel median ──▶ empty background ──SHARP──▶ ─┤
                                                                ├─▶ steady the depth scale
frames vs. background ──▶ what moved (matte) ───────────────────┤
                                                                └─▶ thin, fix, compress ──▶ SPZ + viewer
```

- **SHARP output.** Two layers of 768 × 768 Gaussians in image order. Each one reprojects onto its own pixel, so thinning is just keeping every Nth row and column.
- **Depth scale.** Findings 1 and 2.
- **Matte.** Pixels that differ from the empty background, kept as blobs, with bright sky excluded. It only *chooses* Gaussians; nothing is composited in 2D. Reflections in wet ground are kept, which looks nice.
- **Compression.** Thinned frames are written as [SPZ](https://github.com/nianticlabs/spz): about 10 bytes per splat, about 60 KB per frame for the example.
- **Coordinates.** Everything is in the camera's own frame with SHARP's scale. There's no camera solve or absolute scale; nothing needs it.

**Limits.**
- SHARP guesses what it can't see, so swings past ~70° show invented back sides; the viewer stops there.
- Branches against the sky throw dark blobs; the fog hides most of them.
- Real footage has noisier mattes than the synthetic scene.

## Licences

- **This project:** [MIT](LICENSE).
- **SHARP code** (`pip install`ed from [apple/ml-sharp](https://github.com/apple/ml-sharp)): Apple's sample code licence.
- **SHARP weights:** *Apple Machine Learning Research Model*, research purposes only. Not redistributed here; downloaded from Apple at first build, after you accept the terms in the app. "Apple Machine Learning Research Model is licensed under the Apple Machine Learning Research Model License Agreement." Splat Trails is not affiliated with or endorsed by Apple.
- **Viewer:** [Spark](https://github.com/sparkjsdev/spark) and [three.js](https://threejs.org), both MIT. Their licences are in `splat_trails/web/viewer/js/licenses/`.
- **Example splats and images** (`examples/portland-crosswalk`, `docs/*.jpg`): © the author, not covered by the MIT licence. They were made with SHARP as part of this study and come with its research-only terms.

## Credits

Inspired by vinils' *(x,y,z,t) = 4D* time-trail pieces.
