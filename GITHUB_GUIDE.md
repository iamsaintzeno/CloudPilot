# CloudPilot — GitHub collaboration guide
OpenVerse '26 · Cap RS, Cap S, Cap A, Cap RJ · Windows PowerShell examples

## Read this first
The repository is not created or pushed by this document. Cap RS performs the remote actions only after the team approves the repository name/visibility. All teammates use one shared repository and separate branches; no need to fork. Do not reuse the old Mini repository unless the team and hackathon rules explicitly permit it.

## 1. One-time setup — Cap RS
1. Sign in to GitHub, open https://github.com/new, create **CloudPilot** under the chosen owner/organization, private initially. Leave README, .gitignore and license unchecked. Copy the HTTPS clone URL. Do not publish until the team approves and organizer rules are checked.
2. Settings → Collaborators / Manage access: invite Cap S, Cap A and Cap RJ. Each accepts their own invitation. Never share a personal access token or account.
3. Create a local folder, download the three supplied Markdown files into its root (exact filenames), and open in VS Code.

```powershell
mkdir CloudPilot
cd CloudPilot
# Place README.md, CONTEXT.md, GITHUB_GUIDE.md here before continuing.
git init -b main
git status
git add README.md CONTEXT.md GITHUB_GUIDE.md
git diff --cached
git commit -m "docs: establish CloudPilot prototype context"
git remote add origin https://github.com/OWNER/CloudPilot.git
git remote -v
git push -u origin main
```

Replace OWNER with the actual owner. If Git asks for identity, configure your own name and GitHub email (noreply email is fine):
```powershell
git config user.name "Your Name"
git config user.email "YOUR_GITHUB_EMAIL"
```
Authenticate using Git Credential Manager/browser or an approved GitHub method. Never put tokens in the URL. If GitHub initialized an existing README or other commits, stop and clone that repo instead of force pushing; copy our docs there and commit via normal workflow.

4. Create issues: RS backend+AI+recovery; S frontend; A monitoring; RJ components+QA. Add acceptance IDs from CONTEXT to each issue. Agree on one daily check-in and branch names. Set main as default branch, require review/CI if the repo plan supports it; otherwise enforce manually. No direct pushes after the initial docs commit.
5. RS creates a small reviewed bootstrap PR with .gitignore, .env.example, backend/__init__.py, requirements.txt, shared schema/DB interfaces, and optional test scaffolding. S scaffolds frontend on their branch. A can start demo services in parallel. Tell everyone when contracts/bootstrapping are merged. Avoid using AI to create conflicting folder structures.

## 2. Clone and create individual branches
Every teammate installs Git and VS Code, accepts invitation and clones to their own computer. Run once:
```powershell
git clone https://github.com/OWNER/CloudPilot.git
cd CloudPilot
git switch main
git pull --ff-only origin main
code .
```

Run only your captain's command:
| Captain | Command |
|---|---|
| Cap RS | `git switch -c feat/backend` |
| Cap S | `git switch -c feat/frontend` |
| Cap A | `git switch -c feat/monitoring` |
| Cap RJ | `git switch -c feat/testing-ui` |

First push (only your own):
```powershell
# Cap RS
git push -u origin feat/backend
# Cap S
git push -u origin feat/frontend
# Cap A
git push -u origin feat/monitoring
# Cap RJ
git push -u origin feat/testing-ui
```
If branch already exists remotely, use `git fetch origin` and `git switch --track origin/feat/YOUR-BRANCH` if not local; if local, simply `git switch feat/YOUR-BRANCH`. Do not create duplicate branches or push someone else's branch.

## 3. Scaffold the project by ownership
**RS:** on backend branch, create backend/, backend/tests/, data/ (ignored), .env.example, requirements and ignore file. Share DB helper interface quickly. For PowerShell:
```powershell
New-Item -ItemType Directory -Force backend, backend/tests, data
New-Item -ItemType File backend/__init__.py, backend/requirements.txt, .gitignore, .env.example
```
Only create files if absent; if they exist inspect them rather than overwrite. Requirements and env fields are in CONTEXT. Suggested ignore file:
```gitignore
.venv/
__pycache__/
.pytest_cache/
*.pyc
.env
.env.*
!.env.example
data/
*.db
*.sqlite*
*.log
node_modules/
dist/
.vscode/
```
Keep .env.example and package-lock.json tracked. No model weights, keys, raw private logs or runtime DBs in Git.

**S:** on frontend branch:
```powershell
npm create vite@latest frontend -- --template react-ts
cd frontend
npm install
cd ..
```
Check compatible Node version, commit the scaffold early via PR so RJ has a base. No duplicate scaffold if frontend exists. Publish src/types.ts and fixtures before component work.

**A:** create demo/ and compose.yaml on monitoring branch; use CONTEXT contract and verify Docker Compose on your machine.  
**RJ:** wait for S's scaffold PR or use agreed fixture component skeleton locally; don't create competing frontend scaffolds. Then pull/merge main into your branch and implement assigned files.

## 4. Start of each work session
```powershell
git status
git branch --show-current
git fetch origin
git switch feat/YOUR-BRANCH
git merge origin/main
```
Replace YOUR-BRANCH (e.g. backend, frontend). Make sure working tree is clean first; commit intended changes or stash them deliberately. If you are already on your branch, no need to switch. Resolve conflicts before editing. Never use `git pull` blindly on the wrong branch. If just updating local main:
```powershell
git switch main
git pull --ff-only origin main
git switch feat/YOUR-BRANCH
git merge main
```

## 5. Give your AI agent the same context
Open the repository root in VS Code. With Codex or Copilot, attach/reference all three Markdown files or explicitly request reading them. ChatGPT without local repo access needs the same files plus relevant code excerpts. Copy the shared instructions and captain-specific prompt from CONTEXT section 13. Ask for a plan first and inspect diffs. One coding assistant editing a branch at a time. Never allow an agent to push or change other captains' files without approval.

## 6. Commit and push your work
Small meaningful commits; use explicit file paths. These examples assume files exist; stage only your created/changed assigned files.

```powershell
# Everyone first
git status
git diff

# Cap RS example
git add backend/main.py backend/db.py backend/schemas.py backend/tests/test_api.py
git diff --cached
git commit -m "feat: implement incident API and persistence"
git push

# Cap S example
git add frontend/src/App.tsx frontend/src/api.ts frontend/src/types.ts
git diff --cached
git commit -m "feat: connect incident dashboard"
git push

# Cap A example
git add compose.yaml demo/ backend/monitor.py backend/tests/test_monitor.py
git diff --cached
git commit -m "feat: add demo services and monitor"
git push

# Cap RJ example
git add frontend/src/components/StatusCard.tsx frontend/src/components/EvidenceList.tsx frontend/src/components/IncidentReport.tsx
git diff --cached
git commit -m "feat: add status and evidence components"
git push
```
Execute only your example, not all four. If an accidental file is staged, `git restore --staged path/to/file` unstages without deleting your edits. Review staged diff before commit; don't blindly stage everything after bootstrap. If credentials leak, stop, revoke/rotate them immediately and coordinate repository cleanup; deleting from current file alone is insufficient.

## 7. Pull requests and review
On GitHub choose Compare & pull request; base main, compare your branch. Use:
```text
Title: [Cap X] Short deliverable
Issue: #...
Implemented:
Files changed:
Contract changes: none / describe agreed change
Tests actually run:
Screenshots or sample response (sanitized):
Known limitations / blockers:
```
Request review: RS reviews S/A and executor safety; S reviews RJ and frontend contract; A reviews RS monitor/worker interfaces with RS explaining state transitions; RJ performs smoke verification. At least one teammate other than author reviews each PR. Use draft PRs before integration if needed. Review code, not only AI explanation.

Merge order: bootstrap and S scaffold/fixture types early; A demo/monitor and RS API in small compatible PRs; RJ components after types; S final dashboard integration; RS worker and model, then full smoke test. Exact order depends on dependency readiness. Do not merge broken imports; use fixture/mocked interfaces temporarily and clearly label them. GitHub squash merge is recommended. Main must remain runnable once the first full slice lands.

## 8. Resolve conflicts without losing work
If a merge reports conflicts:
```powershell
git status
# Open the specific conflicting file in VS Code.
# Examine both versions; coordinate with file owner.
# Remove conflict markers only after deciding correct combined content.
git add path/to/resolved-file
git diff --cached
git commit
git push
```
The commit completes the merge only if Git requires one. Run relevant tests before committing. If unsure, `git merge --abort` cancels the in-progress merge; ask owner for help. Do not use accept-all, force push, reset --hard or delete another teammate's work. For already merged bad commits, create a fix branch, `git revert COMMIT_SHA`, test and open PR. Never rewrite shared history.

## 9. After a PR merges
```powershell
git switch main
git pull --ff-only origin main
git status
```
If you have further work on your original branch, merge updated main into it with owner agreement; preferably use a new small branch for independent follow-up fixes. After squash merge, `git branch -d feat/YOUR-BRANCH` may refuse deletion because commit histories differ. Leave the branch rather than force deleting unreviewed work. Keep a clean main for testing.

## 10. Integration and release checklist
After all required PRs merge, each member pulls main and follows README. RS and A run the local controlled recovery together; RJ records results; S checks UI. Run:
```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
cd frontend
npm ci
npm run build
cd ..
git status
```
The current result notes are in `README.md`, `docs/cap-a-a04-closure-a06-monitoring-evidence.md`, and `docs/frontend-acceptance.md`. The originally planned `docs/smoke-checklist.md` and `docs/evaluation.md` are unavailable in this release checkout; do not cite them as completed evidence.
If dependency versions differ, coordinate a lockfile/requirements update by the owner. Run a fresh clone from another machine. Check commit history and tracked files (`git ls-files`), confirm no credentials/data, verify organizer submission requirements. Only after approval, RS may tag the reviewed release:
```powershell
git switch main
git pull --ff-only origin main
git tag -a v0.1.0 -m "OpenVerse CloudPilot prototype"
git push origin v0.1.0
```
No deployment or visibility change until explicitly approved. A team-reported static simulated-data preview is documented in README and the frontend acceptance note; this does not establish backend exposure or recovery behavior. Share final GitHub URL, accepted demo link/video and actual metrics. If public repository required, verify secrets and license before changing visibility. Never present an incomplete model or stub as trained AI.

## 11. Team routine
Post a compact status in team chat every evening: captain, branch, commit/PR, implemented tasks, tests actually run, blocker, next task. Ask for help after 45 minutes blocked. RS handles backend integration, S handles UI integration, A owns evidence quality and demo environment, RJ validates reproduction and reports defects. Keep the full implementation schedule in CONTEXT (Dec 27–Jan 1); update together as needed.

Helpful official references: https://docs.github.com/ · https://git-scm.com/docs · https://fastapi.tiangolo.com/ · https://vite.dev/guide/ · https://docs.docker.com/ · https://docs.ollama.com/
