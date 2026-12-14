# Set up a repository and its agent models

## Provider setup and migration

In **Model configuration**, expand **Custom OpenAI-compatible endpoints**. Pick a template or enter a custom endpoint. Verify the URL and authentication setting with the provider before saving. A template only fills the form. The Docker host address assumes the runtime is reachable from the worker.

A named endpoint with authentication enabled requires its own host credential. If it previously relied on the shared compatible key, configure the named slot before starting a new run. For an endpoint named openrouter, run this command on the host and enter the key at the prompt.

```sh
uv run python scripts/configure_models.py --provider openai_compatible --slot openrouter
```

Use the variable name shown in the form. Use a new ID and key slot when changing the URL. Studio rejects IDs that normalize to the same registered slot, such as team-a and team_a. Remove the host key separately when retiring an endpoint. Keyless endpoints receive no API key. Check the destination before sharing project context. Use model discovery, add a model, then test JSON compatibility. An inference test can incur charges. A listed model alone does not establish that it can execute a task.

## Project settings

1. Open **Repositories** and select a saved repository. Save a draft first for a new project.
2. Choose **Scan repository**. The worker reads GitHub metadata for the configured branch. It checks file names for Python, Node/TypeScript, Angular, .NET and Java Maven projects. It skips symlinks and excluded paths. Oversized or incomplete trees require manual selection.
3. Check the commit and workspace. **Use stack** replaces the draft workspace, verification commands and allowed paths. Review those paths carefully. One workspace runs at a time. A manifest is a hint. Preflight checks the actual layout and baseline.
4. In **Project AI settings**, inherit global defaults or select a model for each role. An explicit run selection takes precedence. Changing global defaults leaves project selections intact.
5. Choose the execution limit. Five calls leave no spare calls for corrections in the normal five-role flow. The lowest of the project, operator and workflow limits applies. Discussions and epic planning have separate accounting. This setting cannot guarantee a dollar ceiling.
6. Save the draft and run preflight. Saving invalidates previous readiness. If a model becomes unavailable, restore access or switch selections and repeat preflight. Existing run configurations remain pinned.

Scanning and editing drafts do not invoke a model or write to GitHub.
