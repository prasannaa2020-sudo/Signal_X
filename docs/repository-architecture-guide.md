# LEO Search & Rescue
## Repository architecture and implementation guide

**Repository:** `prasannaa2020-sudo/Signal_X`  
**Snapshot reviewed:** 2026-12-31  
**Purpose:** explain the repository as it exists today, before adding the hackathon problem statement.

> **Scope note.** This project is a deterministic-style simulation and dashboard, not an operational rescue system. No live beacon, satellite, weather, or distress traffic is connected. The dashboard/CLI, HTTP adapter, and launch script are readable in the supplied archive. The six core Python modules are `.pyc` bytecode compiled for Python 3.15, so their implementation could not be source-reviewed or executed with the available Python 3.14.7. Statements about those modules are identified as project-documented behavior rather than independently confirmed source details.

## 1. Executive summary

Signal_X packages **LEO Search & Rescue**, a simulation of a beacon drifting off Chennai in the Bay of Bengal. It addresses three linked questions:

1. **Where is the beacon now?** A Kalman filter combines noisy GPS fixes, rejects implausible fixes, and propagates an estimate during a simulated GPS outage.
2. **Can a satellite help without GPS?** A Doppler experiment estimates a beacon location from the frequency shift of a simulated radio signal during a low-Earth-orbit pass.
3. **Where might the object drift next?** A particle forecast creates 50% and 95% search-area outlines for several drifting-object types.

The deliverable is unusually presentation-oriented: a browser dashboard, a terminal interface, replayable synthetic packets, and CSV/NMEA/JSON exports. The principal engineering caveat is packaging and auditability: the source archive contains readable UI and integration code, but not readable source for the core models. The reported results also have acknowledged realism and calibration limitations.

## 2. System architecture

```mermaid
flowchart LR
    U[User] --> L[Python 3.15 launcher or CLI]
    L --> H[Local HTTP server]
    H --> A[app_server adapter]
    A --> C[Compiled simulation modules]
    C --> R[Mission JSON and telemetry]
    R --> J[Vanilla JS dashboard]
    J --> V[Map, charts, packet table]
    J --> E[CSV / NMEA / JSON export]
    ENV[Wind and current environment] --> C
```

### Runtime flow

**Desktop launch:** `LEO SAR Dashboard.pyw` checks for Python 3.15, creates a private `.venv` if necessary, installs NumPy and SciPy from `requirements.txt`, and starts a local `ThreadingHTTPServer`. By default it binds to `127.0.0.1` on an OS-selected port. The launcher opens an Edge/Chrome app window when found, otherwise the default browser. An `/api/alive` Server-Sent Events connection lets the launcher detect when the last dashboard window closes.

**Browser startup:** `static/app.js` loads `/api/scenarios`, populates scenario/object selectors, then requests `/api/mission` with the selected settings. The response is used to draw the mission map and timeline, populate accuracy charts and packet data, and construct export links. The browser uses native Canvas and SVG plus plain JavaScript; no external frontend framework is listed.

**HTTP boundary:** `app_server.py` wraps the compiled `server` module. It points that module at `static/` and `data/`, delegates ordinary requests to its handler, and adds `/api/alive` and `/api/export/{csv,nmea,json}`. The export path rebuilds or retrieves a mission using the same query settings as the display. The adapter clamps the mission parameters before calling `server.get_mission_cached`. The base server's implementation is compiled and not readable here.

**Terminal flow:** `main.py` can show an interactive menu or run `report`, `replay`, `compare`, `doppler`, `export`, and `serve`. It imports simulation routines and data from the same modules used by the dashboard, so the two front ends share a modeling core.

## 3. Repository map

The root checkout is a distribution bundle, not the complete unpacked application tree. `leo-sar.zip` contains the launchable layout.

| Path | Role | What can be confirmed |
|---|---|---|
| `README.md` | User-facing product, run instructions, model descriptions, results, limitations | Readable |
| `leo-sar.zip` | Complete app layout: launcher, `main.py`, `app_server.py`, `static/`, dependencies, and module bytecode | Archive contents inspected |
| `leo-sar/LEO SAR Dashboard.pyw` | Desktop bootstrap and browser-window launch | Readable Python |
| `leo-sar/main.py` | CLI, argument parsing, mission reports, replay, compare, Doppler, and exports | Readable Python |
| `leo-sar/app_server.py` | HTTP adapter, lifecycle connection, query normalization, and export routes | Readable Python |
| `leo-sar/static/index.html` | Dashboard tabs, controls, map, charts, packet table, and export links | Readable HTML |
| `leo-sar/static/app.js` | API calls and all client-side interactions/rendering | Readable JavaScript |
| `leo-sar/static/style.css` | Responsive visual design and component styles | Readable CSS |
| `leo-sar/requirements.txt` | Minimum NumPy and SciPy versions | Readable text |
| `leo-sar/modules/*.pyc` | `doppler_sim`, `drift_model`, `environment`, `kalman_filter`, `server`, `synthetic_data` | Bytecode only; Python 3.15 |
| `LEO-SAR-overview.pdf`, `demo.mp4` | Existing short overview and demo material | Present at repository root |

The README describes these files as if they were unpacked at the repository root (`static/`, `modules/`, `main.py`). In the checked-in snapshot, those readable files are inside `leo-sar.zip`; the root has selected `.pyc` files and documentation. A user following the README's download-and-extract steps gets the intended tree.

## 4. Components and responsibilities

| Component | Responsibility in the system |
|---|---|
| `environment` | Scenario wind/current conditions and conversion of direction/speed into movement vectors. Documented as input to drift and mission simulation. |
| `synthetic_data` | Scenario definitions, synthetic beacon/packet generation, mission assembly, and CSV serialization. It joins tracking, Doppler events, environment, and drift outputs. |
| `kalman_filter` | Position/velocity tracking from GPS measurements and uncertainty. README documents outlier gating and blackout propagation. |
| `drift_model` | Particle-based trajectory forecast and search-area contours, parameterized by drifting-object category and environment. |
| `doppler_sim` | Satellite pass geometry, signal/burst generation, frequency extraction, position solver, and Monte Carlo/sweep outputs. |
| `server` | Base HTTP handler, static-file serving, scenario/mission/Doppler APIs, and cached mission access used by the adapter. Details beyond call sites are not source-verifiable. |
| `app_server` | Integrates the base HTTP handler with the packaged static directory, process/window lifecycle, bounded mission query values, and matching exports. |
| `main.py` | Terminal presentation and command-line orchestration over the shared simulation APIs. |
| `static/app.js` | Mission fetch, map interaction, timeline replay, accuracy views, Doppler analysis view, packet filtering, and export-link setup. |
| `static/index.html` / `style.css` | Accessible tab/control structure, responsive layout, visual styling, and empty mount points for JavaScript-rendered data. |

## 5. End-to-end data flow

1. A user chooses a scenario, object type, forecast horizon, and (optionally) filter parameters.
2. The browser serializes those settings as query parameters for `/api/mission`.
3. The server adapter applies limits and calls the cached mission function. The compiled simulation core produces records, event markers, forecast snapshots, summary metrics, NMEA text, and Doppler-related results.
4. The response is rendered in the browser: Canvas draws tracks/uncertainty/search outlines; SVG builds charts and satellite plots; DOM tables show packets and NMEA sentences.
5. Scenario comparison requests the other missions with the same settings. The satellite-pass panel calls `/api/doppler` with pass height, carrier, crystal error, and trial count.
6. Export links call `/api/export/csv`, `/api/export/nmea`, or `/api/export/json` with the current mission settings. CSV contains telemetry records; NMEA contains GPS sentences; JSON contains the mission payload except the duplicate `nmea_text` field.

The terminal path calls the same simulation module APIs directly. `report` prints a map and metrics; `replay` shows packet-level events; `compare` calculates scenario metrics; `doppler` shows pass/Monte Carlo output; `export` writes three files; and `serve` starts the HTTP server.

## 6. Modeling behavior documented by the project

### GPS tracking

- The documented state is east/north position and velocity in metres, updated every five seconds.
- GPS measurement uncertainty is scaled from HDOP, a default 5 m UERE, and a default uncertainty multiplier of 2.
- A squared Mahalanobis-distance gate defaults to 13.8. The README says six injected fixes about 225-230 m away are rejected.
- Five consecutive rejected fixes trigger a filter restart from the latest fix, according to the README.
- During a GPS outage the estimate continues and uncertainty grows. The interface displays this uncertainty rather than presenting the stale GPS coordinate as current.

### LEO Doppler experiment

- The documented example uses a 550 km satellite, roughly 7.6 km/s speed, an 866 MHz carrier, and up to about 19 kHz of Doppler shift.
- The standalone pass view uses 36 bursts, FFT frequency estimates refined by a parabolic peak fit, and nonlinear least squares over along-track position, cross-track position, and beacon crystal error.
- A single pass has a mirror-image cross-track ambiguity. Passes peaking around 40-50 degrees are documented as more favorable than near-overhead passes.
- Important boundary: the mission's inserted Doppler fix is simplified (true position plus random error scaled from solver uncertainty at a fixed angle). The standalone pass view runs the fuller signal/solver chain. The README also notes that each mission uses one fix although one scenario description says two.

### Drift forecast

- The forecast is documented as 500 particles by default, with selectable object categories and forecast horizons up to eight hours in the dashboard.
- Windage uses separate downwind and crosswind coefficients; each particle stays on one side of the wind and receives small wind/current perturbations.
- The model outlines the 50% and 95% of particles closest to the center. The method is attributed to Breivik and Allen (2008).
- Coefficients are explicitly described as simulation starting values, not field measurements.

### Synthetic beacon/environment

The project describes simulated GPS and BeiDou satellites, NMEA sentences with checksums, wind/current conditions, packet signals, battery state, tether state, and transmission cadence. The README cautions that battery saving is shown but not applied to packet generation: packets still arrive every five seconds. The `rw` option is not independent for accuracy evaluation because it receives part of simulated true velocity as drift input; use `cv` for the published accuracy figures.

## 7. Dashboard and user-visible capabilities

| View | Behavior |
|---|---|
| **Mission** | Replay a 30-minute mission; inspect position, uncertainty, battery, signal, satellites, events, and drift forecast; select a time and forecast horizon; pan/zoom and toggle map layers. |
| **Accuracy** | Show actual position error versus stated 95% radius, drift checks, search-area growth, battery, and scenario comparisons. |
| **Satellite pass** | Tune pass elevation, frequency, crystal error, and Monte Carlo trial count; inspect frequency curve, error by elevation, and scatter of simulated pass solutions. |
| **Packets** | Filter packets by GPS availability, rejected fix, or checksum; inspect packet fields and raw NMEA sentences. |
| **Exports** | Download telemetry CSV, GPS NMEA, or full mission JSON matching the selected settings. |
| **Terminal** | Run reports, replay, comparisons, Doppler analysis, export, or the dashboard server without the graphical launcher. |

The UI code includes keyboard navigation for tabs and map controls, accessible labels/roles, responsive layout, and reduced-motion styling. The local browser application uses no network-loaded frontend library.

## 8. Reported results and how to interpret them

README defaults: fishing boat, four-hour forecast, fixed random seed.

| Scenario | Blackout and tracking | Satellite result and four-hour search area |
|---|---|---|
| Full rescue mission | 2 min 45 s blackout; 11.1 m filter RMS; 88% inside the stated 95% radius | Error 15.3 -> 14.8 m; area 26.4 km^2 |
| Heavy GPS jamming | 8 min 5 s blackout; 19.2 m filter RMS; 99% inside the stated 95% radius | Error 36.1 -> 30.2 m; area 14.6 km^2 |
| Squall, low battery | 2 min 5 s blackout; 9.4 m filter RMS; 93% inside the stated 95% radius | Error 6.8 -> 8.5 m; area 74.3 km^2 |

These are project-reported simulation outputs, not independently reproduced here. They show the satellite update is not guaranteed to improve the estimate, and forecast area can be driven more by weather/object assumptions than by tracking error. The main scenario's 88% containment is below the nominal 95%; the README itself calls the radius slightly overconfident.

## 9. Running and operating constraints

- **Required interpreter:** Python 3.15, because the core bytecode is compiled for that version. This environment has Python 3.14.7, so the application was not run here.
- **Dependencies:** `numpy>=2.4`, `scipy>=1.17`. The desktop launcher creates `.venv` and installs them on first use; this first install needs internet.
- **Windows GUI:** extract the ZIP and double-click `LEO SAR Dashboard.pyw`.
- **CLI:** run `python main.py` for a menu, or use one of the commands listed in `main.py`. `run.bat` creates/uses `.venv` and installs requirements.
- **Server:** default CLI port is 8080; the GUI launcher asks the OS for a free port by default. The dashboard server binds to loopback in the desktop launcher.
- **Dashboard:** no live data integration; the app operates on generated scenarios.

The CLI and dashboard do not expose identical ranges: the CLI parser allows `--hours` from 1 to 48, while the dashboard HTTP adapter clamps `horizon_h` to 0.5-8. The published dashboard scope is up to eight hours. This is worth aligning/documenting so a CLI user does not infer a supported horizon from the parser alone.

## 10. Repository assessment: strengths and limitations

**Strengths**

- One coherent story links filtering, satellite localization, and search-area prediction.
- Deterministic scenario generation makes repeatable demos and comparisons possible.
- Dashboard and CLI share the same simulation APIs, and exports support downstream inspection.
- UI explains uncertainty and includes packet-level evidence rather than showing only a single map marker.
- README openly documents key simulation simplifications and a calibration shortfall.

**Limitations / evidence gaps**

- Core module source is absent; bytecode-only modules reduce reviewability, patchability, portability, and trust in scientific claims.
- No tests, CI workflow, dependency lock, or packaging metadata are present in the inspected repository/archive listing.
- The 95% confidence region is not calibrated to 95% in the main reported scenario (88% containment).
- Simulated truth and forecast share the same drift assumptions, making reported results optimistic relative to real seas.
- Mission-level Doppler fusion is simplified, battery-aware cadence is not simulated, and JSON includes formula-derived fields that the README says are not used by the dashboard.
- The local interpreter is 3.14.7, so runtime behavior and numerical outputs were not independently executed or validated.
- No operational data source, telemetry ingestion, or decision-safety process is present. The tool should not be used to guide real rescue operations.

## 11. Five high-value improvement ideas

1. **Restore readable, versioned model source.** Check in the six `.py` modules, retain the bytecode only as a build artifact if needed, document model interfaces, and pin a tested Python/dependency matrix. This is the prerequisite for meaningful review and future contributions.
2. **Calibrate forecasts against independent truth.** Add out-of-model drift cases and repeated seeded trials; report empirical coverage, interval calibration, and error distributions. Treat a nominal 95% region as acceptable only when independent tests demonstrate its coverage.
3. **Close the loop on satellite and battery behavior.** Feed actual simulated Doppler solver measurements/covariance into the mission filter rather than adding a simplified position perturbation. Make battery level change packet cadence in the simulation and update charts/exports to reflect what happened.
4. **Build a reproducible test and CI baseline.** Cover filter gates/reinitialization, NMEA checksums, deterministic mission summaries, export consistency, API parameter bounds, and edge cases in Doppler geometry; run supported Python/dependency versions automatically.
5. **Add a provenance-aware real-data adapter as a separate mode.** Prototype weather/current and beacon inputs behind explicit interfaces, preserve timestamps/source/quality, and keep simulation visibly separate. Require domain validation and safety review before presenting any live-mode output as rescue guidance.

## 12. Glossary

| Term | Meaning here |
|---|---|
| **HDOP** | Horizontal dilution of precision; a geometry-related scaling factor for GPS uncertainty. |
| **UERE** | User-equivalent range error used to translate satellite measurement error into position uncertainty. |
| **Mahalanobis gate** | A covariance-aware distance test used to reject measurements inconsistent with a filter estimate. |
| **NMEA** | Text sentence format used for GPS/navigation data. |
| **Doppler shift** | Apparent radio-frequency change caused by relative motion between satellite and beacon. |
| **Particle forecast** | Many sampled trajectories used to estimate a future drift distribution and search region. |
| **RMS / RMSE** | Root-mean-square error, a summary of typical squared error magnitude. |

## Evidence and source boundary

This guide is based on the checked-in `README.md`, the contents of `leo-sar.zip` (including readable launch, CLI, adapter, HTML, JavaScript, CSS, and requirements files), and the existing `LEO-SAR-overview.pdf`. The six core simulation modules and base HTTP server are Python 3.15 `.pyc` files. Their README descriptions and call sites inform this guide, but do not substitute for review of readable model source. The demo video was not used as source-code evidence. The problem statement has not yet been provided and is therefore not used to judge hackathon fit.
