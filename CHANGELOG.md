# Changelog

Synthetic patients, research use, not medical advice.

## Diabetes Ward 1.0.0rc1 (release candidate)

- Three agent tasks: `diabetes-ward-001`, `-002`, `-003`. 50 intake records, 20 managed people, 28 rounds of 12 hours.
- Three public container images: workstation, hospital (simulator, with the task patients) and separate verifier.
- Public evaluation tasks, not held-out instances.
- Deterministic score `100 × (20D + 50M) / 70`, offline. AI record review optional, off by default, live judge unverified.
- Hospital and verifier source, image build files, HUD and Prime Intellect adapters.
- Harbor task folders and an example agent.
- The hospital image contains the Diabetes World 0.1.0rc2 package. Its simulator is the same as in 0.1.0rc3, which changes only
  the playground's web server and its web dependency.

## Diabetes World 0.1.0rc3 (release candidate)

- Cleaned distribution copy of the simulator; the engine is open and readable. No interface change from 0.1.0rc1.
- Playground on Windows: a web address can no longer be read as a network share path (0.1.0rc2, not published, had this fault).
- The `diabetesworld` Python package: `DiabetesWorld` environment, `run_episodes`, command line.
- 50 stored synthetic cases: 42 for management, 8 for diagnosis. No patient is generated at run time.
- Browser playground, Docker recipe, six example scripts. Needs numpy only; works offline.
