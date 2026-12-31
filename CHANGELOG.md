# Changelog

## 0.5.0
- **The web deck**: DanEQ in a browser tab at https://fourzerosix.github.io/DanEQ/, with the parametric EQ, all eleven effects, pitch, tempo and
  SCREW, 17 views, 32 themes, a shelf of public domain recordings, your own files, recording, and links that carry a whole setup. The signal
  path is a port of this package, and the tests compare the two sample by sample
- **Parametric EQ**: every band has its own frequency, Q and type (`-` `=` `;` `'` `y` `\`), and the dots on the response curve can be dragged
- `--import FILE` reads Equalizer APO text: curves from the web deck, AutoEq's ParametricEQ.txt, or `--export` on another machine
- Record the output to a WAV with `w` or `--record FILE`
- `X` chops: it jumps back a beat, for that chopped and screwed feel
- Two new views, Skyline (the city from the logo) and Shoreline (after the photo of Pops and Dan), and two themes, `emerald` and `shoreline`
- Eight real recordings in the clip library: Bessie Smith and Louis Armstrong, Rhapsody in Blue, King Oliver, US Air Force bands, Satie
- New art: a slim header, an icon, a social card and three prints made from family photos
- Fix: dragging faders, dots and panel borders works in real terminals; DanEQ asked them for clicks but never for movement
- Mouse events no longer depend on the curses version, so Macs get the modern form too: clicks work past column 223
- Fix: `ffmpeg` no longer swallows key presses while it decodes a track (m4a, AAC, or anything when `soundfile` is not installed)
- Fix: `Esc` opens the menu, but keys the terminal library has no name for no longer do
- Fix: faders, presets and bypass no longer click; changes crossfade over one block. Pause, play and seek fade too
- Fix: a playlist whose first track cannot be read skips it instead of sitting there silent
- Fix: one missing file in a playlist no longer stops the whole playlist; names with an equals sign, `.pls` files and UTF-8 marks are read correctly
- Fix: `--once` could play forever when a repeat mode was saved from an earlier session
- Fix: on systems that are not in English, `pactl` output was translated and the default output was not found
- Fix: a crash at startup when SSH forwards a locale that the machine does not have, and with damaged settings or `clips.json` files
- Fix: the help screen was cut off on short terminals; it now uses two columns or scrolls
- Fix: the vectorscope printed warnings over the interface when one channel was silent; one broken sample no longer mutes the EQ for good
- CI and release checks run on Intel Mac runners, because GitHub is often out of arm64 ones
- Fix: a folder that has the same name as a clip no longer hides the clip

## 0.4.6
- Fix theme background painting in the curses TUI.
- Fix theme background rendering on macOS and limited-color curses terminals.
- Improve cross-platform terminal color handling.
- Repair the portable Makefile version-bump workflow.

## 0.4.5
- File player: open files, folders and .m3u/.pls playlists from the command line or with `O` (in-app file browser with
  marking, hidden files, remembered folder); transport bar with previous, back, play/pause, forward, next, seek bar,
  shuffle and repeat; keys Space, `z`, `x`, `<`, `>`, `R`, `S`; mouse clickable; `--repeat`, `--shuffle`, `--once`, `--recursive`
- Pitch, tempo and SCREW knobs (the Speed page of the FX rack, last tab): WSOLA time stretching plus a cubic resampler,
  click-free while moving, bit-exact when neutral; SCREW slows pitch and tempo together and its knob is a styrofoam cup;
  `--pitch`, `--tempo`, `--screw`; `daneq --selftest` now checks them
- Public domain movie dialogue: The Jazz Singer (1927) and three scenes from Night of the Living Dead (1968),
  cut from the full film on demand with ffmpeg (`--clip jazzsinger|barbra|farmhouse|fire`)
- Theme background true/false like btop (`B`, Esc menu, `--transparent`); exact tints on terminals that allow palette changes
- 10 new themes (30 total): tokyonight, solarized, monokai, catppuccin, everforest, rosepine, kanagawa, sakura, toxic, bubblegum
- 4 new visualizations (15 total): tunnel, plasma, aurora and analog VU meters
- Esc menu: open file, transport items, back to live input, theme background
- Space no longer toggles an effect (use `o`); Space is play/pause
- Tests: playback engine, playlists, browser, clip slicing, and a pseudo-terminal test that drives the real interface

## 0.4.2
- Fix CI and release builds: copies of the test files in `scripts/` made pytest abort with "import file mismatch"
  (exit code 2) on every runner. `setup.cfg` now pins `testpaths = tests` so stray files cannot do that again
- GitHub Actions: checkout v5 and setup-python v6 (Node 24)

## 0.4.1
- Fix: nerd mode and its test crashed on macOS (no /proc); this also broke the macOS CI job that gates releases
- License changed to GPL-3.0
- Docs site: logo, screenshot gallery, teal theme; deploys on pushes to main as well as on releases
- README logo uses an absolute URL so it renders on PyPI and Docker Hub
- Release workflow files, CI, dependabot and issue templates are all in the repo

## 0.4.0
- macOS support: PortAudio backend (`sounddevice`) with BlackHole loopback capture, automatic output switching via
  `switchaudio-osx`, `--backend`, `--input`, `--output`, `--list-devices`; nerd mode works without /proc
- Installer rewritten for Linux and macOS (virtualenv, Homebrew, PATH handling, `--uninstall`)
- Packaging moved to `setup.cfg` so old pip/setuptools no longer produce an `UNKNOWN` package
- Esc menu (btop style) with submenus for view, bar style, theme and preset, plus an About page
- New public domain tunes: Amazing Grace (from the public domain HymnWiki score), Twinkle Twinkle, Row Row Row Your
  Boat, Jingle Bells, Silent Night, Yankee Doodle, Oh! Susanna, Pachelbel's Canon
- README rewritten: install per platform, dependencies, many usage examples, effects reference, troubleshooting
- CI runs on Linux and macOS

## 0.3.0
- Fluidity: 60 fps loop with time-based physics (attack/release, gravity peak caps), spatial smoothing,
  multi-resolution FFT (long window for bass, short for treble)
- Bar styles (`g`, `--style`): braille, line, mirror, dots, blocks, ascii
- 20 color themes with 24-step gradients (`c`/`C`, `--theme`); frequency-zoned bar coloring
- Effects rack (`f`): compressor, overdrive, bitcrusher, megaphone, phaser, flanger, chorus, tremolo,
  echo, reverb, stereo widener, with braille rotary knobs, mouse and keyboard control
- Response panel now shades boost and cut areas
- Resizable panels: `(` `)` `{` `}` and mouse drag on panel borders
- New views (`v`/`V`, `--view`): waterfall, scope, vectorscope, radial, vinyl record, reel-to-reel tape deck,
  fire, starfield, ripples, matrix rain
- Nerd mode (`n`, `--nerd`): audio processes (CPU, memory, sparklines), PulseAudio/PipeWire streams,
  devices, ALSA hardware, DSP load graph
- Test signals: animal suite (17 animals + `--zoo`), `--cartoon`, `--loudspeaker`, `--binaural`
  (`--beat`, `--carrier`), `--dialup`, `--dtmf`, `--siren`, `--morse`, chiptune melodies, white/brown noise
- Public domain clip library fetched on demand (`--clip moon|infamy|fdr|jfk|cuba`, or any path or URL)
- Optional `soundfile` decoder (`pip install daneq[audio]`) for hosts without ffmpeg
- Soft knee limiter, FX state saved in the config

## 0.2.0
- Renamed to DanEQ
- Three analyzer views: spectrum, braille waterfall, oscilloscope (`v`)
- Color themes: classic, ice, fire, synthwave, mono (`c`, `--theme`)
- Help overlay (`?`)
- Auto headroom (`a`) sets the preamp so boosts cannot clip
- Export settings as Equalizer APO / EasyEffects style text (`e`, `daneq --export`)
- `--preset NAME`, `--list-presets`
- Soft knee limiter replaces hard clipping

## 0.1.0
- Initial release: 4/6/8/10 band EQ, braille spectrum, response curve, meters, mouse support
