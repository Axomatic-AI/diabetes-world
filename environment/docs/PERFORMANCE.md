# Performance

Measured on one laptop: AMD Ryzen 7 7840HS (16 logical processors), 15 GB RAM, Windows 11, Docker Desktop 29.7.2
(WSL2, 7.4 GB). Numpy 2.3.5, one thread. Indicative figures, not limits or guarantees; other work on the machine was not
controlled. Speed and memory were measured with 0.1.0rc1, which runs the same calculations as 0.1.0rc3. Sizes are of 0.1.0rc3.

| Measure | Linux container | Windows 11 native |
|---|---|---|
| `docker compose up -d --wait` until healthy (3 runs, image already loaded) | 2.1 s | - |
| One 14-day episode through the SDK: median / slowest of 43 cases | 0.45 s / 1.2 s | 0.52 s / 1.6 s |
| One decision through the playground API: median / max (5 episodes, one patient) | 0.17 s / 0.34 s | not measured |
| Playground memory, idle | 46 MiB | not measured |
| Playground memory during episodes (highest `docker stats` sample) | 95 MiB | not measured |
| SDK process, peak memory over the 43 episodes | 54 MiB | 48 MiB |

The other 7 of the 50 cases end after the diagnosis (no decisions to simulate). The API times include the simulation
and saving the case, and were measured inside the container, so browser drawing is not included.

| Size | |
|---|---|
| Wheel | 0.8 MB |
| Source archive | 2.2 MB |
| Image archive (`docker save`, gzip) | 73 MB |
| Image filesystem, uncompressed | 216 MB |
