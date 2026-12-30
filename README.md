# Signal_X[README_Beacon.md](https://github.com/user-attachments/files/37020657/README_Beacon.md)
# LEO Search & Rescue

**Finds a drifting vessel when GPS fails, and predicts where rescuers should search next.**

![The dashboard replaying a mission](docs/images/preview.gif)

**[Watch the demo video (95 seconds)](docs/demo.mp4)** · **[Read the 4-page overview (PDF)](docs/LEO-SAR-overview.pdf)** · **[Run it yourself](#run-it)**

> All data in this project is simulated. No live beacon, satellite or distress traffic is involved.

## The problem

A disabled boat does not stay where it was last seen. Wind and current carry it away, its beacon battery runs down, and GPS can drop out or report a false position. Rescuers then need to know two things: where is it now, and how large an area must we search?

This project simulates a beacon adrift in the Bay of Bengal, off Chennai, and works through both questions:

1. **Track it.** A Kalman filter combines noisy GPS fixes, rejects impossible jumps and keeps estimating through a blackout.
2. **Back it up.** A low-Earth-orbit (LEO) satellite can locate the beacon from the Doppler shift of its radio signal, without GPS.
3. **Predict it.** 500 simulated drift paths show the area that most likely contains the vessel hours later.

## What the dashboard shows

| View | What you can do |
|---|---|
| **Mission** | Replay the 30-minute mission on a map. See position, uncertainty, battery, signal and satellites at any moment, and the search area up to 8 hours ahead. |
| **Accuracy** | Compare the filter's real error with the error it claims, and compare all three scenarios. |
| **Satellite pass** | Change the pass height, radio frequency or crystal error and see how well one pass locates the beacon. |
| **Packets** | Read every beacon packet with its raw NMEA GPS sentences. Export to CSV, NMEA or JSON. |

**During a GPS blackout**, the blue circle shows the position uncertainty growing. The red cross is a false GPS fix that the filter rejected.

![GPS blackout](docs/images/blackout.png)

<details>
<summary>More screenshots</summary>

**Mission**
![Mission view](docs/images/mission.png)

**Accuracy**
![Accuracy view](docs/images/accuracy.png)

**Satellite pass**
![Satellite pass view](docs/images/satellite-pass.png)

**Packets**
![Packets view](docs/images/packets.png)

</details>

## Run it

You need **Python 3.15**. Other versions will not work, because the core modules are compiled for 3.15.

**Windows**

1. Install Python 3.15 from [python.org](https://www.python.org/downloads/).
2. On this page, choose **Code**, then **Download ZIP**, and extract it.
3. Double-click **LEO SAR Dashboard.pyw**.

The first run installs numpy and scipy, which takes a minute or two and needs internet. After that it works offline. The program closes itself after you close its window.

**macOS or Linux**

```bash
python3.15 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python "LEO SAR Dashboard.pyw"
```

**Terminal version** (optional). On Windows, `run.bat` opens a menu, or you can give a command directly:

```bat
run.bat report low_battery_storm --object life_raft
run.bat compare
```

## How it works

```mermaid
flowchart LR
    E[environment<br>wind and current] --> S[synthetic_data<br>beacon, GPS, battery, radio]
    K[kalman_filter<br>tracking] --> S
    P[doppler_sim<br>satellite pass] --> S
    D[drift_model<br>search area] --> S
    E --> D
    S --> V[server] --> U[Dashboard]
```

### Tracking: `kalman_filter`

- The state is position and velocity in metres east and north, updated every 5 seconds.
- Each GPS fix is weighted by its quality: `sigma = inflate × HDOP × UERE`. Here HDOP describes the satellite geometry, UERE is the range error (5 m by default), and `inflate` (2 by default) allows for GPS errors that drift slowly instead of averaging out.
- **False fixes are rejected.** A fix is dropped when its squared Mahalanobis distance is above 13.8, which a genuine fix would exceed about once in 1,000 times. The simulated false fixes land about 225 to 230 m away, and all six are caught.
- **It can recover from being wrong.** Five rejections in a row mean the filter itself is probably lost, so it restarts from the latest fix.

### Search area: `drift_model`

- It follows the Breivik & Allen (2008) approach: many particles, each with slightly different drift behaviour.
- Wind pushes an object at `L = a × W + b`, where `W` is wind speed, with separate values for downwind and crosswind. This is more realistic than a flat percentage of the wind.
- Each particle drifts to the left or right of the wind and stays on that side, which is why the area spreads sideways. Small random changes in wind and current are added on top.
- The outline is drawn around the 95% of particles closest to the centre, and again for the closest 50%.

| Drifting object | Downwind `a` | Crosswind `a` | Search area after 4 h |
|---|---:|---:|---:|
| Life raft | 4.8% | 1.5% | 48.5 km² |
| Fishing boat | 3.7% | 1.1% | 26.4 km² |
| Detached beacon | 2.1% | 0.5% | 10.3 km² |
| Person in water | 1.2% | 0.3% | 7.3 km² |

*Main scenario. The coefficients are starting values chosen for this simulation, not field measurements.*

### Satellite location: `doppler_sim`

- A satellite 550 km up moves at about 7.6 km/s, so the beacon's 866 MHz signal shifts by up to 19 kHz during a pass. The shape of that curve depends on where the beacon is.
- Each of 36 short bursts is turned into a frequency with an FFT, and refined by fitting a parabola to the peak.
- Nonlinear least squares then solves for three unknowns together: distance along the track, distance across it, and the error of the beacon's crystal.
- **One pass always has two answers**, mirror images on either side of the satellite's track. The dashboard shows how far apart they are.
- **Higher is not better.** The error is smallest for passes peaking at 40 to 50°, and about five times larger near overhead (84°), because the curve then says little about sideways distance.

### Beacon and environment: `synthetic_data`, `environment`

- GPS and BeiDou satellites with individual signal strengths, and valid NMEA sentences with real checksums.
- During a blackout, old coordinates are marked as stale instead of being trusted.
- The beacon's sending policy slows from every 10 seconds to every 120 seconds as the battery drops.
- Wind is described by where it comes **from** and current by where it goes **to**, so one function handles each conversion.

## Results

Default settings, fishing boat, 4-hour forecast. Every scenario uses a fixed random seed, so you will get the same numbers.

| Scenario | GPS blackout | Position error (RMS) | True position inside 95% radius | Error before → after satellite fix | Search area |
|---|---:|---:|---:|---:|---:|
| Full rescue mission | 2 min 45 s | 11.1 m | 88% | 15.3 → 14.8 m | 26.4 km² |
| Heavy GPS jamming | 8 min 5 s | 19.2 m | 99% | 36.1 → 30.2 m | 14.6 km² |
| Squall, low battery | 2 min 5 s | 9.4 m | 93% | 6.8 → 8.5 m | 74.3 km² |

What we take from this:

- The filter stays within 50 m of the true position, even through an 8-minute blackout.
- The satellite fix helps most in the longest blackout. In a short one, the filter's own estimate is already better, and the fix can make it slightly worse.
- Weather matters more than tracking error. The squall gives a search area five times larger than the jamming scenario, although its tracking error is half the size.

## Limits and simplifications

- **The results are a best case.** The simulated vessel moves with the same wind, current and drift equations that the forecast uses. Real seas would not match the model this closely.
- **The 95% radius is slightly overconfident.** In the main scenario it contains the true position 88% of the time.
- **The satellite fix inside a mission is simplified.** It is the true position plus a random error scaled from the solver's uncertainty, at a fixed angle. The **Satellite pass** view runs the full signal and solver chain. Each mission uses one fix, although the jamming scenario's description mentions two.
- **Battery saving is shown but not applied.** The simulation still produces a packet every 5 seconds.
- **Use the "constant velocity" motion model for accuracy figures.** The "random walk" option receives part of the simulated true velocity as its drift input, so its error is not an independent result.
- **Ignore two fields in the JSON export.** `fused_error_m` and `area_after_new_fix_km2` (also `search_area_after_fix_km2`) come from fixed formulas, not from the simulation. The dashboard does not use them.
- **The six core modules are supplied compiled** (`.pyc`), so they run but cannot be read here.

## What is in this repository

| Path | Contents |
|---|---|
| `LEO SAR Dashboard.pyw` | Opens the dashboard |
| `static/` | Dashboard page: map, charts and controls, with no outside libraries |
| `app_server.py` | Connects the dashboard to the simulation |
| `modules/` | The six core modules |
| `main.py`, `run.bat` | Terminal version |
| `docs/` | Demo video, PDF overview and screenshots |

## Credits

- Drift method: Ø. Breivik and A. A. Allen, "An operational search and rescue model for the Norwegian Sea and the North Sea", *Journal of Marine Systems*, 2008.
- Built with Python, [NumPy](https://numpy.org) and [SciPy](https://scipy.org).
- The dashboard, launcher, demo video and documentation were made with help from Claude (Anthropic).
