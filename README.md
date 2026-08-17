# Computer Use Multi-Session

Run multiple parallel Claude computer-use sessions, each in its own isolated Docker container with its own desktop.

## Architecture

```
Browser (localhost:8000)
    |
    v
Session Manager (FastAPI)  <-->  PostgreSQL
    |
    |-- manages lifecycle of per-session containers
    |-- serves the frontend
    |
    v
┌──────────────────┐  ┌──────────────────┐
│ computer_use_1   │  │ computer_use_2   │  ...
│ (Claude + Xvfb)  │  │ (Claude + Xvfb)  │
│ VNC + noVNC      │  │ VNC + noVNC      │
└──────────────────┘  └──────────────────┘
```

- **PostgreSQL** — stores chat history and session metadata
- **Session Manager** — creates/destroys per-session containers, tracks status, serves the frontend
- **Computer Use containers** — each runs Claude + desktop (Xvfb + VNC + noVNC), exposed on random host ports
- **Frontend** — connects directly to each container's API for chat and VNC

## Setup

### 1. Start PostgreSQL

```bash
docker compose -f postgres.yaml up -d
```

### 2. Build the computer_use image

```bash
./build.sh
```

### 3. Build the session_manager image

```bash
./build_sm.sh
```

### 4. Start the session manager

```bash
ANTHROPIC_API_KEY=sk-ant-... ./runSessionManager.sh
```

### 5. Open the app

Visit [http://localhost:8000](http://localhost:8000)

## How It Works

1. Click **+ New Chat** — an empty session is created in the DB and a Docker container starts in the background
2. The VNC panel connects to the container's desktop once it's ready
3. Type a message — the frontend sends it directly to the container's API, which runs the Claude sampling loop
4. Each session gets its own isolated container with its own desktop, API key, and chat history
5. Hover a session in the list to see its container name and uptime
6. Click the **Logs** button in the chat header to inspect raw HTTP exchanges with the Anthropic API

## Scripts

| Script | Purpose |
|---|---|
| `build.sh` | Build the `computer_use` Docker image |
| `build_sm.sh` | Build the `session_manager` Docker image |
| `runSessionManager.sh` | Start the session manager container |
| `postgres.yaml` | Docker Compose for PostgreSQL |
