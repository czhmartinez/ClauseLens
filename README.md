# ClauseLens

[简体中文](README.zh-CN.md) · [Upstream API](UPSTREAM-INTEGRATION.md) · [License](LICENSE) · [Reproducible demo](DEMO.md) · [Third-party notices](THIRD-PARTY-NOTICES.md)

ClauseLens is a bilingual workspace for reviewing and drafting contracts. Use it to compare a contract against your own rules and templates, cross-check approval and attachment data, and keep the supporting evidence alongside the findings. It works on its own or alongside an existing OA, ERP, or CLM system.

## What you can do

- **Intake and cross-check.** Upload a document or accept a submission from another system. Review the extracted parties, dates, and amounts alongside approval fields and attachments.
- **Review against your standards.** Maintain rule sets, templates, clauses, and legal references. Examine findings and supporting text before making a decision. Import policy rules from [Excel, CSV, or JSON](RULE-IMPORT.md).
- **Draft and compare.** Work from templates and negotiation positions, compare revisions, and keep a review history.
- **Switch the interface language.** English and Simplified Chinese cover the workspace. Contract text and user-authored content stay in their original language.

The included rule set and sample contracts are fictional demonstration material. No customer contracts, credentials, or private policy library are provided. The legal review workflow needs a suitable reference library and model configuration. ClauseLens does not approve contracts or replace qualified legal review.

## Run locally

Use a terminal with Node 22 and npm 10 (see [the frontend manifest](frontend/package.json)), Python 3.12 (see [the backend manifest](backend/pyproject.toml)), `uv`, and `redis-server`.

From the project root:

```sh
(cd backend && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e .)
(cd frontend && npm ci)
bash start-local.sh
```

At the prompt, set a unique password of at least 12 characters for the local `local-admin` account. Open **http://127.0.0.1:5178**, sign in, and try a [fictional contract](samples/). The toolbar switches the interface language and appearance (System, Light, or Dark). Appearance is also available before signing in and is saved in your browser. The launcher binds the frontend, API, and Redis to loopback on ports 5178, 8008, and 6388. Local database and bootstrap state are kept in `backend/.clauselens/`; do not publish this directory.

For a server deployment, see the [backend schema setup](backend/README.md). Build the frontend with `npm run build`; use `VITE_API_BASE_URL` for the deployed API address and `VITE_BASE_PATH` if serving the UI under a subdirectory. The local launcher is not a production deployment. Configure HTTPS, access controls, backups, authorized model endpoints, and data handling before processing real contracts.

## Connect another system

The [versioned intake API](UPSTREAM-INTEGRATION.md) accepts text or PDF, DOCX, and TXT uploads, optionally with normalized approval fields. A retry using the same source record, revision, and request body returns the existing record. A new revision is required if the request changes. Intake does not start a review, approve a contract, or write back to the upstream system.

## License and commercial use

ClauseLens project code is **source-available** under the [PolyForm Noncommercial License 1.0.0](LICENSE). Uses outside the permissions granted by that license require a separate written license from the rights holder. For commercial licensing, contact the project maintainer. Third-party components, including bundled fonts and runtime assets, remain subject to their own licenses; the project license does not replace them.
