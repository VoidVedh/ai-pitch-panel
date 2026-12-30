# AI Pitch Panel — Employee User Guide

AI Pitch Panel helps you rehearse your project pitch before external visitors arrive. Think of it as a **rehearsal coach, not a lie detector** — when the sharks cannot find something in your repo or live app, they ask politely so you can clarify or improve your framing before the real meeting.

## 1. Create Your Account & Private Repos
1. Open AI Pitch Panel in your browser and create an account (minimum 10-character password).
2. All projects you submit are **private to your account**.
3. If your repository is private on GitHub, scroll to **Account, private repos & privacy**, paste a read-only GitHub Personal Access Token (`Contents: Read-only`), and click **Save encrypted token**. The token is stored encrypted and never displayed again.

## 2. Submit a Project & Review the Fact Sheet
1. Enter your GitHub repository URL (`https://github.com/owner/repo`), live app URL (on an allowlisted host), and a one-sentence description of what your product does and for whom.
2. Check **I am allowed to test this app**.
3. *(Optional)* Expand **test account credentials** if your live app requires login — credentials are stored encrypted and used only by the isolated explorer.
4. Click **Study my project**. A background job clones the repo (without executing any code), scans and redacts any secrets, detects routes across frameworks (FastAPI, Flask, Express, Django, Spring, PHP/Laravel, Next.js), and indexes the code in ChromaDB.
5. **Approve routes before Demo Check**: Nothing is probed automatically. Review the Fact Sheet, click **Select safe GET routes** (or check individual read-only routes — side-effectful routes like `/logout` or `/delete` are highlighted with a caution badge and unchecked by default), then click **Run demo check**.
6. You can adjust any feature's status (`working`, `partial`, `planned`, `untested`, `not found`) — the app keeps the **measured status** separate from your override so you can see any gap clearly.

## 3. Rehearse in the Five-Shark Pitch Room
- **Top**: Five AI Sharks (**Market**, **Code**, **UI/UX**, **Logic**, **Security**). Each evaluates your claims independently against code and live-app evidence; a moderator selects the single most important doubt (maximum 2 per section, no repeats).
- **Centre**: Live screenshots captured from your approved workflows.
- **Corner**: Optional private camera preview (click **Turn on camera** and confirm consent). Video stays on your device, is never recorded, and checks only looking away (no emotion detection).
- **Below**:
  1. Choose your **Visitor type** (`Client`, `Investor`, `Technical lead`, or `Auditor`), **Pitch section** (`Problem`, `Demo`, `Proof`, `Limits`, `Next step`), and **Language** (`English`, `हिन्दी`, `मराठी`, or `Mixed`).
  2. Type your pitch or click **Start local mic** (audio is transcribed on our own server with local Faster-Whisper and deleted immediately — never sent to browser cloud APIs).
  3. Drafts save automatically per section and clear cleanly when switching sections or after submission.
  4. Click **Ask the sharks**. When a shark asks a question, answer it in the **Answer** box to get a verdict (`strong`, `partial`, or `weak`), constructive feedback, and at most one follow-up question.

## 4. Read Your Saved Report & Retry Weak Sections
Click **Show report** to view:
- **Readiness score (0–100)** with exact point-by-point reasons.
- **Weak or incomplete answers** paired with stronger, evidence-backed phrasing.
- **Security summary** (redacted secret locations, risky GET routes, deployed vs repo commit match).
- **Actionable roadmap** prioritized for your upcoming demo.
- **Delivery coaching (private — visible only to you)**: acoustic long pauses, multilingual fillers, speaking pace (WPM), deliberate restarts (stuttering is never scored), and MediaPipe looking-away count.
- **Progress across attempts**: click **Retry weak sections** to start a new attempt focused on your weakest section and track your score improvement.

## 5. Delete Your Data Anytime
In **Account, private repos & privacy**, click **Delete my data** and confirm with your password to permanently erase your account, encrypted tokens, projects, ChromaDB indices, screenshots, transcripts, and reports.
