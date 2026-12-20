# lab-server

The backend for the **Remote Robotics Learning Lab**, part of an EPICS in IEEE project with the IEEE Chicago Section.

It handles everything about **people and sessions**: who is signed in, which student is on which robot station, how much time is left, checking submitted code, sending it to the station to run, and passing the results back to the student's browser. It never controls a robot directly.

---

## About the project

The **Remote Robotics Learning Lab** lets high school students program real robots from anywhere, using only a school Chromebook and a web browser. The robots live in one lab. Students sign in, pick a robot, write Python in the browser, press Run and watch the robot move on a live camera feed. Between sessions every robot resets itself, so the lab runs **with no one in the room**.

### The three tracks

Students move through three kinds of robots, from beginner to advanced:

| Track | Level | Stations | What's at each station | What students learn |
|---|---|---|---|---|
| **Maze Robot** | Entry | 5 | A Makeblock mBot2 | Motor control, sensors, line following, obstacle avoidance |
| **Robotic Arm** | Intermediate | 2 | Two 6-axis SO-ARM101 arms (one leader, one follower) and a depth camera | Pick-and-place, inverse kinematics, leader/follower imitation learning |
| **Self-Driving Vehicle** | Advanced | 3 | A self-built 1/10 scale RC truck with a Jetson Orin Nano Super, 360° LiDAR, a camera and wireless charging | SLAM navigation and deep-learning visual driving through an obstacle course |

Students choose a track, and the system gives them any free station in it.

### How the repos fit together

| Repo | Role |
|---|---|
| [`lab-web`](https://github.com/ieee-chicago-epics/lab-web) | The website students, teachers and admins use |
| [`lab-server`](https://github.com/ieee-chicago-epics/lab-server) | The backend: sign-in, sessions, code checks, station control, health and alerts |
| [`lab-station`](https://github.com/ieee-chicago-epics/lab-station) | Runs on each robot's computer: runs student code safely, drives the robot and resets it |
| [`lab-sdk`](https://github.com/ieee-chicago-epics/lab-sdk) | The Python library students use to control the robots |

```
 Student browser ──▶ lab-web ──▶ lab-server ──▶ lab-station (one per robot) ──▶ Robot
                                                  runs student code that uses lab-sdk
```

### Design rules

- **No human in the room.** Every station resets its robot and its surroundings, recharges, checks itself and recovers from crashes on its own. A person is only called when automatic recovery fails.
- **A reset isn't done until it's verified.** A station is only offered to the next student after a camera check confirms everything is back at the start.
- **Safety is enforced on the robot side.** Student code can only *ask* the robot to move. A trusted driver on the station enforces speed, position and time limits.
- **Every run starts clean.** Student code runs in a fresh, locked-down container that is deleted afterwards.
- **Every failure has a fallback:** take the station out of service safely and alert someone.

The first milestone builds the full loop on the Robotic Arm, using a mock station until the hardware is ready. The Maze Robot and the Self-Driving Vehicle follow.

---

## Where this fits

```
 ┌────────────┐     HTTPS + WebSocket     ┌──────────────┐    Station API    ┌──────────────┐
 │  lab-web   │ ────────────────────────▶ │  lab-server  │ ────────────────▶ │ lab-station  │ ──▶ Robot
 │ (browser)  │ ◀──── output, status ──── │  (backend)   │ ◀──── events ──── │ (per robot)  │
 └────────────┘                           └──────┬───────┘                   └──────────────┘
                                                 │
                                           ┌─────▼──────┐
                                           │ PostgreSQL │
                                           └────────────┘
```

- Runs on the **lab server** (a mini PC in the lab), behind the Caddy web server, which handles HTTPS.
- There is **one** backend for the whole lab, and **one `lab-station` per robot**.
- `lab-web` talks to this backend. This backend talks to each `lab-station` through the **Station API** (defined in the [`lab-station`](https://github.com/ieee-chicago-epics/lab-station) README).

---

## The finished repo

When everything is built, `lab-server` is the one backend for the whole lab. It runs on the lab server behind Caddy (HTTPS) and does the following:

- **Sign-in and roles:** Google sign-in, limited to approved school domains. Roles for students, teachers and admins, each seeing only what they should.
- **Tracks and booking:** students choose a track (Maze Robot, Robotic Arm, Self-Driving Vehicle) and join now or book a time slot across schools. Every slot includes time for the reset afterwards. Students who don't show up lose the slot after a grace period.
- **Smart station assignment:** only verified, available stations are handed out. Robots with a low battery can't be booked, and the vehicles take turns charging. If a station fails, the next student is moved to another robot of the same track.
- **Code checks:** syntax, allowed imports and size are checked before any code reaches a robot, with clear messages and line numbers. This catches mistakes early; the real security is the station's container.
- **Run and stop:** sends code to the student's station, stops it on request and records every run.
- **Live updates:** streams program output, sensor data, station status and the session timer to the browser over a WebSocket. A student who reconnects gets their view back.
- **Live video:** gives each student the camera stream (WebRTC) for their station.
- **Session end and reset:** when a session ends, stops the program and runs the station's full reset (robot, surroundings, charging, camera check), with retries. The station is offered again only after the reset passes.
- **Health and recovery:** tracks every station's heartbeat and state (available, reserved, running, resetting, charging, needs attention, offline). Schedules daily self-tests, can power-cycle a frozen station remotely, and sends alerts (Discord or Slack) when something needs a person.
- **Teacher and admin tools:** student progress for teachers. Station health, remote reset and power-cycle for admins.
- **Reporting:** anonymized usage metrics (session counts, completion rates). Only the minimum student data is stored.

---

## What to build

### Milestone 1: first full loop

| # | Feature | Details |
|---|---|---|
| 1 | **App skeleton** | FastAPI app, config from environment variables, health check endpoint (`GET /health`). |
| 2 | **Database** | PostgreSQL tables: `users`, `stations`, `sessions`, `runs`. Use migrations. |
| 3 | **Google sign-in** | OAuth / OpenID Connect with Google. Create the user on first sign-in. Use secure session cookies. |
| 4 | **Station registry** | Know each station (id, robot type, address) and track its live status from heartbeats. |
| 5 | **Join a station** | Assign a free station to the student, start the session timer and return the session details. |
| 6 | **Code checks** | Before sending code: check syntax, allowed imports and size. Reject with a clear message and line number. This only catches mistakes early; the real security is in the station's container. |
| 7 | **Run / stop** | Send code to the station (`/run`), stop it (`/stop`), and record each run in the database. |
| 8 | **Live stream to browser** | Receive station `/events` and forward output, errors and status to the student's WebSocket. |
| 9 | **Session end** | When time runs out: stop any running program, call the station's full `/reset`, and only mark the station available after a successful reset. |
| 10 | **Station health** | Mark a station offline when heartbeats stop. Mark it "Needs attention" when a reset fails. Send an alert (Discord or Slack webhook). |
| 11 | **Mock station support** | Works with the mock station from `lab-station`, so everything can be tested without hardware. |

### Later

- Booking time slots across schools, with no-show handling and a grace period
- Roles: student, teacher, admin; sign-in limited to approved school domains
- Battery-aware booking (robots that are charging can't be booked)
- Teacher and admin endpoints (progress, station health, remote fixes)
- Metrics for reporting (session counts, completion rates), anonymized

---

## Tech stack

| Tech | Used for |
|---|---|
| **Python 3.12 + FastAPI** | The API |
| **Uvicorn** | Runs the app |
| **PostgreSQL** | Database |
| **SQLAlchemy + Alembic** | Database access and migrations |
| **Authlib** (or similar) | Google OAuth / OpenID Connect |
| **WebSockets** (FastAPI built-in) | Live updates to the browser |
| **httpx** | Calling the Station API |
| **pytest** | Tests |
| **Docker Compose** | Running the backend and database locally |

---

## Web API (used by `lab-web`)

Draft. Agree on any change before building it.

| Method | Path | Purpose | Returns |
|---|---|---|---|
| GET | `/auth/login` | Start Google sign-in | Redirect to Google |
| GET | `/auth/callback` | Google sends the user back here | Sets session cookie, redirects to app |
| GET | `/me` | Current user | `{id, name, email}` |
| GET | `/tracks` | List the tracks in order, and whether any of their stations is free | `[{id, name, level, available}]` |
| GET | `/stations` | List stations and their status, in track order | `[{id, robot_type, track_name, level, status}]` |
| POST | `/sessions` | Join a track: `{track_id}` picks a free station in it; no body picks any free station | `{session_id, station_id, robot_type, track_name, ends_at, video_url}` |
| POST | `/sessions/{id}/runs` | Submit code `{code}` | `{run_id}` (201) or `{errors: [{line, message}]}` (400) |
| POST | `/runs/{id}/stop` | Stop a running program | `{ok}` |
| POST | `/sessions/{id}/reset-robot` | Send the robot home | `{ok}` |
| POST | `/sessions/{id}/end` | Leave early: stops the program and starts the station's full reset | `{ok}` |
| WS | `/sessions/{id}/stream` | Live events | see below |

**Tracks** (`robot_type` is the track id), in display order: `mbot` = Maze Robot (Entry), `arm` = Robotic Arm (Intermediate), `vehicle` = Self-Driving Vehicle (Advanced). Tracks are stored in the `tracks` table and added by the migrations. The seed adds one mock station per robot: `mbot-1`…`mbot-5`, `arm-1`, `arm-2`, `vehicle-1`…`vehicle-3`. A station is free when its robot reports `available` and no student holds it; `GET /stations` shows a held station as `in_use`.

**Code checks:** before code is sent to a station, `POST /sessions/{id}/runs` checks it and answers 400 with `{errors: [{line, message}]}` if the code is over 20 KB, has a syntax error, or imports anything other than `lab`, `math`, `random` and `time` (each such import is reported with its line). These checks only catch mistakes early; the real security is the station's container.

**WebSocket events** (JSON, one per message):

```json
{"type": "run_started", "run_id": "..."}
{"type": "output", "run_id": "...", "stream": "stdout", "text": "Moving joint 1...\n"}
{"type": "run_ended", "run_id": "...", "reason": "finished | stopped | error | timeout", "exit_code": 0}
{"type": "station_status", "status": "available | running | resetting | charging | needs_attention | offline"}
{"type": "timer", "ends_at": "2026-11-10T15:30:00Z"}
{"type": "session_ended", "reason": "left | time_up"}
{"type": "reset_progress", "step": "stop | robot | environment | verify", "status": "ok | failed"}
```

**Reset robot:** `POST /sessions/{id}/reset-robot` asks the station to send the robot home (`/reset` with `kind: "home"`). It is refused with 409 while a program is running (stop it first) or after the session has ended, and with 503 if the station doesn't answer. The station's `reset_progress` events are passed on to the browser.

**Ending a session:** when a student leaves or the time runs out (checked every few seconds), the backend stops any running program, sends `session_ended` to the browser and asks the station for a full reset. The station is not offered again until it sends `reset_done` with `ok: true`. If the reset is refused or fails, `GET /stations` shows the station as `needs_attention`, and it stays out of use until someone fixes it.

**Station health and alerts:** the backend keeps each station's state from the heartbeats on its `/events` stream, so `/tracks`, `/stations` and joining a session don't ask every station for its status. A station that sends no heartbeat for 15 seconds is `offline`, and browsers in a session on it get a `station_status` event. A station also `needs_attention` when it sends a `fault` event (the message is saved in `stations.fault`); like a failed reset, it isn't offered to students until a person clears it in the database. Every few seconds the backend checks each station and sends an alert to the webhook in `ALERT_WEBHOOK_URL` (Discord or Slack) when a station goes `offline` or `needs_attention`, and when it recovers. Without a webhook URL, alerts are only logged.

---

## Suggested structure

```
lab-server/
├── app/
│   ├── main.py          FastAPI app
│   ├── auth/            Google sign-in, session cookies (later)
│   ├── tracks/          the three tracks and their availability
│   ├── sessions/        joining a track, timers, ending sessions
│   ├── runs/            code checks, run/stop, run records
│   ├── stations/        Station API client, station events, heartbeats, health
│   ├── realtime/        WebSocket hub for browsers
│   ├── db/              models, database connection, seed data
│   └── config.py
├── migrations/          Alembic database migrations
├── tests/
├── docker-compose.yml   backend + PostgreSQL
├── pyproject.toml
└── README.md
```

---

## Getting started

### Prerequisites

- **Docker Desktop** (or Docker Engine with the Compose plugin). Check with `docker compose version`.
- **Git**
- For running tests outside Docker: **Python 3.12**

### Run the backend and database

```bash
git clone https://github.com/ieee-chicago-epics/lab-server.git
cd lab-server
cp .env.example .env      # then edit .env and set a real POSTGRES_PASSWORD (also in DATABASE_URL)
docker compose up --build
```

This starts PostgreSQL and the backend. Then check:

- <http://localhost:8000/health> returns `{"ok": true}`
- <http://localhost:8000/docs> opens the interactive API docs

### Set up the database

With the containers running, in a second terminal:

```bash
docker compose exec backend alembic upgrade head    # create or update the tables
docker compose exec backend python -m app.db.seed   # add the fake user and the 10 mock stations
```

Both commands are safe to run again. Run `alembic upgrade head` again whenever you pull new migrations.

**Changing the tables:** edit the models in `app/db/models.py`, then generate a migration and check it before committing:

```bash
docker compose exec backend alembic revision --autogenerate -m "describe the change"
```

The file is created inside the container, so copy it out with `docker compose cp backend:/app/migrations/versions/. migrations/versions/`.

Stop with `Ctrl+C`. Run `docker compose down` to remove the containers; add `-v` to also delete the database data.

### Configuration

Settings come from environment variables or a local `.env` file (see `.env.example`). The real `.env` is git-ignored: never commit it.

### Run tests

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

---

## Ground rules

- All changes go through a **pull request** and are reviewed before merging.
- Keep PRs small: one feature or fix each.
- **Never commit secrets.** Google client secrets, database passwords and webhook URLs go in a local `.env` file, which is git-ignored. This repo is public.
- Changes to the Web API must be agreed with the `lab-web` side and updated in this README.
- Changes to the Station API must be agreed with the `lab-station` side.
