# Putting the Hub online for teachers to test, for free

```
teachers' browsers ──► Render free web service (Docker): pages + API + slip reader
                              │  data in its own tables (schema "hub")        │ uploads + models
                              ▼                                               ▼
                  Supabase Postgres (Gryphon's Lair project)      Supabase Storage, private bucket "hub-data"
```
Vercel can sit in front as the public address (`vercel.json`), or teachers can use the `onrender.com` address directly.

Use **made-up names only** while it's online, and keep `PB_GEMINI_PAID=test` until you have a paid Gemini key.

(Hugging Face used to be the plan, but its Docker Spaces now need a paid plan. Any Docker host works: the container listens on `$PORT`.)

## What to know first
- **Free means it sleeps.** Render's free service stops after 15 minutes with no visitors and wakes in about a minute when someone opens it. Open the site a minute before a demo. Your data is safe in Supabase meanwhile.
- **512 MB of memory.** That is too small for the TrOCR handwriting model, so the server is built without it and **Gemini reads the slip** (whole front and back photos in test mode). Without a working Gemini key, slips are read by the classic engine and are much rougher.
- **Supabase free projects pause after a week with no use.** If it ever pauses, press Restore in the dashboard.
- **Your Gryphon's Lair data is not touched.** The Hub makes its own schema called `hub` (users, bookings, warnings, events and so on). `hub` is not exposed through Supabase's API, so Gryphon's Lair's public key can't reach it. To look at the tables: Table Editor → schema dropdown → `hub`.
- Photos of slips and the trained models are copied to the private bucket `hub-data` every few seconds. Check Storage → hub-data shows "Private".
- **Free Supabase has no automatic backups.** Run `pb cli backup` now and then (it writes every table to CSV files).
- Pick the Render region nearest your Supabase project (Singapore for both if you can); pages feel slower if they're far apart.
- Render's free hosting has no promises. If teachers will use it for real, move to a paid always-on host.

## One-time setup
1. **Supabase values.** Dashboard → click **Connect** (top) → **Direct** tab → set the method to **Session pooler** → copy the address that starts `postgresql://postgres.…`, and put your database password where it says `[YOUR-PASSWORD]` (Project Settings → Database → Reset database password if you've lost it). Then Project Settings → API → copy the **Project URL** and the **service_role** key. These go only into Render's settings (step 4). Never in a file, GitHub, chat, or `config.js`.
2. **GitHub.** Make a **private** repo with this folder's contents (the `data` folder and `.env` are already ignored) and push.
3. **Render.** Make a free account at render.com (sign in with GitHub). New + → **Blueprint** → pick the repo. It reads `render.yaml` and asks for the secret values.
4. **Fill in the values.** `PB_DATABASE_URL` (the address from step 1), `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `GEMINI_API_KEY` (keya,keyb), `PB_FIRST_TEACHER_EMAIL`, `PB_FIRST_TEACHER_NAME`, `PB_FIRST_TEACHER_PASSWORD` (a temporary password). The rest are set already.
5. **Wait for the build** (about 5 to 10 minutes). When it says Live, open `<your address>/api/health`: it shows `{"ok": true}`. The first start creates the `hub` schema and tables by itself.
6. **Sign in** with the first teacher's email and temporary password, choose your own password, then in Admin → Roles & logins add people one by one or **Add many at once** with a CSV (`email,name,role,class,reg,dept,position`). Download the passwords it shows; they appear only once.
7. **Name list:** Admin → Name list, import the made-up VWTS spreadsheet.
8. **Trained character model** (reads reg no., class, date and time without Gemini): from your laptop, with `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` in `.env`: `pb cli push-models`. Then Render → Manual Deploy → Restart, so it loads.

## Using the Vercel address
1. Put `vercel.json` in its own Git repo (not the Gryphon's Lair one) and import it at vercel.com. Change `destination` to your Render address.
2. Add the Render variable `PB_ALLOWED_ORIGINS=<your-project>.vercel.app`, so logins from that address aren't blocked.

## Day to day
- **Update the site:** push to GitHub; Render rebuilds by itself.
- **Back up:** on your laptop put `PB_DATABASE_URL` in `.env` (or set it for one command) and run `pb cli backup`; it saves each table as a CSV file in `data\backups`. Slip photos are already in the bucket.
- **Try it on the laptop first:** with `PB_DATABASE_URL` set, `pb.bat` runs against Supabase; leave it empty to use the local `pb.db`. Don't point a laptop test at the live data.
- **With a bigger host:** build with `--build-arg WITH_TROCR=1` to include the handwriting model (needs about 2 GB of memory).

## Limits
- Sign-in attempts are rate-limited in memory, fine for one server.
- Student data on a server is a PDPA matter. Get the school's go-ahead before real names go in.

---

# Option B: Vercel (no sleeping, 2 GB, Singapore)

The whole site runs as one Vercel Function (`api/index.py`); `vercel.json` sets the Singapore region and copies `frontend/` to Vercel's CDN. Nothing is kept on the function's disk: data is in Supabase Postgres, slip photos go straight to the private bucket.

1. **Database address.** Supabase → Connect → **Transaction pooler** (port **6543**), password filled in. (Many short-lived instances share the pooler; the session pooler would run out of connections.) Best: a Supabase project in the **Singapore** region.
2. **Vercel.** vercel.com → Add New → Project → import the private GitHub repo. Framework preset **Other**; leave the build settings (they come from `vercel.json`).
3. **Environment variables** (Project → Settings → Environment Variables): `PB_DATABASE_URL` (step 1), `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `PB_SECRET_KEY` (any long random text; keep it the same forever), `PB_HTTPS=1`, `GEMINI_API_KEY`, `PB_CLOUD_READER=gemini`, `PB_GEMINI_PAID=test`, and optionally `PB_FIRST_TEACHER_EMAIL/NAME/PASSWORD` for a brand-new database.
4. **Deploy.** Open `<your>.vercel.app/api/health`. After the first successful start you can add `PB_SKIP_INIT=1` to save about a second on cold starts.
5. Hobby (free) is for non-commercial use, which fits a school project. Limits that matter: 4.5 MB per request (the site shrinks slip photos in the browser before sending), 300 seconds per request, 2 GB of memory.

What changes compared with Render: no in-memory read cache on the server (separate instances can't share it), a 10-second instead of 30-second login cache, outgoing emails stay in the Emails page (no background sending), and the first request after a quiet spell takes a moment to start the function.
