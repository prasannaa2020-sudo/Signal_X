# Signal_X: LEO Satellite-Based Maritime Search & Rescue

**Team Signal X · INGENIUM'27 · Problem statement PS-03**

When a boat gets into trouble, rescuers need one answer: **where do we search?**
Our beacon sends its position by radio. Our software cleans up that position, keeps estimating when GPS fails, uses a satellite pass as a backup, and draws the area to search over the next hours.

![Demo](docs/images/demo.gif)

**▶ [Full demo video (77 s)](docs/demo.mp4) · 📄 [Project guide (PDF)](docs/Project_Guide.pdf)**

> **What is real and what is simulated?** The ocean, satellites, radio link and beacon data in this dashboard are **simulated**, because we cannot stage a real open-sea drift or a satellite pass. The Kalman filter, Doppler solver and drift model that process the data are real, working code. See [Status](#status).

## Results

Averages over **100 random worlds per scenario**, each with a new sea, new noise and a new vessel. Repeat it with `python tools/validate.py`.

| Checked against the hidden truth | Full mission | 70-min GPS blackout | Squall, low battery |
|---|---|---|---|
| True position inside our 95% circle | 95.7% | 99.0% | 99.9% |
| True position inside the search area | 96.2% | 97.5% | 97.2% |
| Error before → after the satellite fix | 13 → 13 m | **273 → 129 m** | 14 → 14 m |
| 95% radius before → after the satellite fix | 42 → 43 m | **3.2 km → 672 m** | 58 → 60 m |
| Search area after 4 hours | 53 km² | 42 km² | 104 km² |

**How to read this**
- A 95% circle should hold the truth about 95% of the time. Far below 95% would be overconfident. Ours are on target or slightly cautious.
- The satellite fix only helps after a **long** blackout. When GPS was lost for just a minute or two, the filter's own estimate is already better.
- These are simulation results, not a sea trial.

## Run it

You need [Python 3.10 or newer](https://www.python.org/downloads/).

**Windows:** download this repository (**Code → Download ZIP**), unzip it, and double-click `LEO_SAR_Dashboard.pyw`. The first start installs numpy and scipy, which takes a minute or two.

**Any system:**

```
python -m pip install -r requirements.txt
python main.py serve
```

Then open <http://127.0.0.1:8080>. For text reports, a replay and data export, run `python main.py`.

## What the dashboard shows

| Tab | What to look at |
|---|---|
| **Mission** | Press **Play**. Blue is our estimate and black is the truth. Pick 1 h, 2 h or 4 h to see the search area. The black ring is where the boat really went. |
| **Accuracy** | Our real error against the radius we claim, and all scenarios side by side |
| **Satellite pass** | The frequency curve, the solved position and 100 repeated passes |
| **Packets** | Every radio message, lost ones included, with the raw GPS text |

![Mission](docs/images/mission.png)

## How it works

```mermaid
flowchart LR
    A[Beacon<br/>GPS, sensors, battery] -- radio message --> B[Ground receiver<br/>satellite payload replica]
    B --> C[Kalman filter<br/>position, speed, uncertainty]
    S[Satellite pass<br/>Doppler solver] -- when GPS is lost --> C
    W[Wind and current forecast] --> D
    C --> D[Drift model<br/>500 particles]
    D --> E[Search area]
```

### 1. Kalman filter: guess, measure, blend
[`modules/kalman_filter.py`](modules/kalman_filter.py)

The filter guesses where the beacon moved, compares the guess with the new GPS fix, and blends the two, trusting the surer one more.

- **State:** east, north, east speed, north speed (constant-velocity model)
- **GPS error:** `σ = HDOP × 5 m`, doubled before use because GPS errors wander slowly
- **95% radius:** `2.4477 × σ`, the exact value for a two-dimensional bell curve
- **False jumps:** a fix too far from the guess is rejected (Mahalanobis distance² above 13.8). After five rejections in a row the filter accepts it was wrong and restarts.

### 2. Satellite Doppler: position without GPS
[`modules/doppler_sim.py`](modules/doppler_sim.py)

Like a passing ambulance siren, the beacon's radio pitch is higher as the satellite approaches and lower as it leaves. The shape of that curve depends on where the beacon is.

- The satellite flies a circular orbit at 550 km, about 7.6 km/s. At 866 MHz the shift reaches about 19 kHz.
- Each burst's frequency is measured with an FFT. Least squares then solves for the position along the track, across the track, and the beacon crystal's own error.
- **One pass always gives two answers**, mirrored either side of the satellite's track. They are hundreds of km apart, so the last known position tells us which is right.

### 3. Drift model: where to search
[`modules/drift_model.py`](modules/drift_model.py)

500 virtual boats start inside the Kalman circle. Each is carried by the current plus **leeway**, the push of the wind on the object: `leeway speed = a × wind + b`. The method follows Breivik & Allen (2008).

Every virtual boat gets slightly different numbers **and its own guess of how wrong the weather forecast is**. The search area is the outline around the innermost 95%.

### 4. Beacon behaviour
[`modules/sample_data.py`](modules/sample_data.py)

The beacon sends every 10 s on a full battery and slows to every 120 s when nearly empty. Messages can be damaged on the way. A lost message is never used by the filter.

## The details judges may ask about

- **The software never sees the truth.** The true position is used only to create the measurements and to grade the results.
- **The forecast is deliberately wrong.** The simulated sea differs from the forecast by about 1.5 m/s of wind and 0.06 m/s of current per axis. Without this, any drift forecast looks unrealistically good.
- **The standard missions are typical, not the best.** Code picked the one closest to the median of 100 random worlds.
- **The season is right.** The missions are set in December, so wind comes from the north-east and the coastal current runs south.
- **The satellite position is the solver's real answer**, with its real error, not the true position plus noise.

## Limits

- Noise levels, message loss, battery use, leeway numbers and forecast errors are **our assumptions**. We will replace them with measurements.
- The Doppler model assumes a steady crystal and a beacon that stays still during the pass. A real crystal wanders, so real results will be worse. A temperature-controlled crystal (TCXO) will probably be needed.
- Wind and current are synthetic. Live forecast data is not connected yet.
- We use a linear Kalman filter for tracking. The non-linear part, Doppler, is solved by least squares.

## Status

| Part | State |
|---|---|
| Kalman filter, Doppler solver, drift model, dashboard | Working on simulated data |
| GPS module | Working; its fixes were also used to test the Kalman filter |
| LoRa radio link and beacon sensors | In progress |
| Real wind and current forecasts | Next |
| Float test on water, battery measurements | Planned |

## Files

```
LEO_SAR_Dashboard.pyw    double-click to start (Windows)
main.py                  reports, replay, export, server
modules/                 the maths: filter, Doppler, drift, sea, mission, web server
static/                  the dashboard page
tools/validate.py        checks our claims in many random worlds
tests/test_core.py       small checks with known answers
sample_data/             one mission as CSV and as raw GPS text
docs/                    video, PDF guide, pictures
```

## Radio band

866 MHz is inside India's licence-exempt 865–868 MHz band for short-range devices (G.S.R. 853(E), December 2021). Power and duty-cycle limits apply and must be checked for the final beacon.

## References

1. Breivik, Ø. and Allen, A. (2008). An operational search and rescue model for the Norwegian Sea and the North Sea. [arXiv:1111.1102](https://arxiv.org/abs/1111.1102)
2. Labbe, R. [Kalman and Bayesian Filters in Python](https://github.com/rlabbe/Kalman-and-Bayesian-Filters-in-Python)
3. Argos. [How Argos works](https://www.argos-system.org/using-argos/how-argos-works/) (satellite Doppler positioning in daily use)
4. u-blox. NEO-M8 Data Sheet, UBX-15031086 (our beacon will use a NEO-8M module)
5. Shetye, S. R. et al. (1996). Hydrography and circulation in the western Bay of Bengal during the northeast monsoon. *Journal of Geophysical Research*, 101(C6), 14011–14025
6. Brushett, B. A. et al. (2017). [Application of leeway drift data to predict the drift of panga skiffs](https://researchprofiles.canberra.edu.au/en/publications/application-of-leeway-drift-data-to-predict-the-drift-of-panga-sk/). *Applied Ocean Research* 67, 109–124 (used GFS winds)
7. Hart-Davis, M. G. and Backeberg, B. C. (2021). [Towards a particle trajectory modelling approach in support of South African search and rescue operations at sea](https://doi.org/10.1080/1755876X.2021.1911485) (used Copernicus Marine currents)
8. Liu, Q. et al. (2026). [Geometric Performance Analysis of Doppler-Based Positioning with a Single LEO Satellite](https://arxiv.org/abs/2603.19499)
9. Government of India. Use of Low Power Equipment in the Frequency Band 865–868 MHz for Short Range Devices (Exemption from Licence) Rules, 2021, G.S.R. 853(E)


## Team Signal X

Rithulan V · G Rakshana · Sriram R M · Prasannaa Jagan Chokkalingam · Hanshikaa S

## Credits

Built with Python, NumPy and SciPy.
