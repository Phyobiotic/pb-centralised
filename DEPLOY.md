# Putting the Hub online for teachers to test, for free

```
teachers' browsers ──► Hugging Face Space (free, Docker): pages + API + slip reader
                              │  data in its own tables (schema "hub")        │ uploads + models
                              ▼                                               ▼
                  Supabase Postgres (Gryphon's Lair project)      Supabase Storage, private bucket "hub-data"
```
Vercel can sit in front as the public address (`vercel.json`), or teachers can use the `hf.space` address directly.

Use **made-up names only** while it's online, and keep `PB_GEMINI_PAID=test` until you have a paid Gemini key.

## What to know first
- **Free means it sleeps.** A free Space stops after about 2 days with no visitors and wakes in a minute or two when someone opens it. Your data is safe in Supabase meanwhile.
- **The Space has to be public** (private Spaces ask visitors to sign in to Hugging Face). Only the code is public. Student data, logins and keys are never in the repository: they're in the Space's secrets and the private bucket. The site still needs a login for everything.
- **Supabase free projects pause after a week with no use.** The Gryphon's Lair desk keeps it awake when it's in use; if it ever pauses, press Restore in the dashboard.
- **Your Gryphon's Lair data is not touched.** The Hub makes its own schema called `hub` (tables: users, bookings, warnings, events and so on). Gryphon's Lair only reads `public`, and `hub` is not exposed through Supabase's API, so its public key can't reach the Hub's tables. To look at them: Table Editor → schema dropdown → `hub`.
- Photos of slips and the trained models can't live in a table, so they are copied to the private bucket `hub-data` every few seconds. Check Storage → hub-data shows "Private".
- **Free Supabase has no automatic backups.** Run `pb cli backup` now and then (it writes every table to CSV files).
- The Space and the database talk over the internet, so pick a Space region near your Supabase project if you can; pages feel slower if they're far apart.
- When the two sites merge, the `hub` tables can move into `public` or stay put.

## One-time setup
1. **Supabase keys.** Dashboard → Project Settings → API → copy the **Project URL** and the **service_role** key (for the file bucket). Then click **Connect** at the top → **Session pooler** → copy the URI and put your database password in place of `[YOUR-PASSWORD]` (Project Settings → Database → reset password if you've lost it). These go only into the Space's secrets (step 4). Never in a file, GitHub, or `config.js`.
2. **Hugging Face.** Make a free account → New Space → name `ripb-hub`, SDK **Docker**, **Public**, blank template.
3. **Send the code.** `git clone https://huggingface.co/spaces/<you>/ripb-hub`, copy into it: `backend`, `frontend`, `Dockerfile`, `requirements.txt`, `requirements-trocr.txt`, `.dockerignore`, and `deploy/hf-README.md` renamed to `README.md`. Then `git add . && git commit -m "Hub" && git push` (use a Hugging Face access token as the password).
4. **Secrets.** Space → Settings → Variables and secrets. Secrets: `PB_DATABASE_URL` (the pooler URI), `SUPABASE_SERVICE_KEY`, `PB_SECRET_KEY` (a long random string), `GEMINI_API_KEY` (keya,keyb), `PB_FIRST_TEACHER_PASSWORD` (a temporary password). Variables: `SUPABASE_URL`, `PB_CLOUD_READER=gemini`, `PB_GEMINI_PAID=test`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `PB_FIRST_TEACHER_EMAIL`, `PB_FIRST_TEACHER_NAME`.
5. **Wait for the build** (10 to 20 minutes the first time). When it says Running, open `<space address>/api/health`: it shows `{"ok": true}`. The first start creates the `hub` schema and tables by itself.
6. **Sign in** with the first teacher's email and temporary password, choose your own password, then in Admin → Roles & logins add people one by one or **Add many at once** with a CSV (`email,name,role,class,reg,dept,position`). Download the passwords it shows; they appear only once.
7. **Name list:** Admin → Name list, import the made-up VWTS spreadsheet.
8. **Trained character model:** from your laptop, with `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` in `.env`: `pb cli push-models`. Then Space → Settings → Factory reboot, so it loads. Without this, slips say the character model isn't trained.

## Using the Vercel address
1. Put `vercel.json` in its own Git repo (not the Gryphon's Lair one) and import it at vercel.com. Change `destination` to your Space's address (`https://<you>-ripb-hub.hf.space`).
2. Add the Space variable `PB_ALLOWED_ORIGINS=<your-project>.vercel.app`, so logins from that address aren't blocked.

## Day to day
- **Update the site:** push to the Space repo.
- **Back up:** on your laptop put `PB_DATABASE_URL` in `.env` (or set it for one command) and run `pb cli backup`; it saves each table as a CSV file in `data\backups`. Slip photos are already in the bucket.
- **Try it on the laptop first:** with `PB_DATABASE_URL` set, `pb.bat` runs against Supabase; leave it empty to use the local `pb.db`. Don't point a laptop test at the live data.
- **If the build fails on TrOCR:** add the build variable `WITH_TROCR=0` (Space settings → Variables, tick "available at build"). Names are then read by Gemini plus the classic engine.

## Limits
- Sign-in attempts are rate-limited in memory, fine for one server.
- Free hosting has no promises. If teachers will use it for real, move to a paid always-on host.
- Student data on a server is a PDPA matter. Get the school's go-ahead before real names go in.
