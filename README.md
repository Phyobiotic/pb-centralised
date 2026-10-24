# RIPB Hub

The Raffles Institution Prefectorial Board's website: booking slips, the Verbal Warning Tracking
System (VWTS), duty rosters, the calendar and announcements, all in one place.

* **Prefects** submit bookings by photographing the signed booking slip, log verbal warnings, and see their duties
  and the status of their slips.
* **Standards** are prefects who can also see the full VWTS list (every prefect's warnings, and the Students table).
* **Exco** can also see the full VWTS list, manage logins, the name list, rosters, announcements and settings, and
  add or remove calendar events.
* **Teachers** are the only accounts that review slips (*Slips* page: mark them processed or rejected), plus
  everything exco can do.
* Anyone can read announcements and public calendar events without signing in.

## Set up on Windows

1. Install **Python 3.10 or newer** from python.org. Tick *Add python.exe to PATH*.
2. Install **Tesseract OCR** (the Windows installer from UB Mannheim:
   https://github.com/UB-Mannheim/tesseract/wiki). It's used to read names until the better engine is set up.
3. Double-click **`setup.bat`**. It installs everything, trains the starter character model and
   creates the first teacher account. Write down the temporary password it prints.
4. Double-click **`run.bat`** and open http://localhost:8000. Sign in and choose your own password.
5. In **Admin → Name list & rosters**, import the VWTS spreadsheet (tick *Also import the warnings*
   to bring the existing warnings across) and the term's duty roster.
6. In **Admin → Roles & logins**, add the prefects (or use the commands below). Use their full names exactly as
   on the roster so their duties show up.
7. In **Admin → Settings → Term**, set the Monday of week 1, so roster weeks turn into dates.

## Adding users

The easiest way is **Admin → Roles & logins** on the site (exco or teacher login). From a Command Prompt in
this folder you can also use `pb cli`:

```
pb cli create-user prefect@students.ri.edu.sg "Alex Tan Wei Ming" prefect --class 3C --reg 23
pb cli create-user standards@students.ri.edu.sg "Sam Lee Jun Hao" standards --class 2D --reg 7
pb cli create-user exco@students.ri.edu.sg "Jordan Ng Kai Wen" exco --class 4A --reg 12
pb cli create-user teacher.ic@ri.edu.sg "Ms Teacher" teacher
```

Roles: `prefect`, `standards`, `exco`, `teacher`. Each command prints a **temporary password**: give it to the
person privately; they choose their own when they first sign in. Add `--set-password` to type the password
yourself instead.

Many at once, from a CSV with the columns `email,name,role,class,reg`:

```
pb cli import-users users.csv
```

The temporary passwords go into `new-passwords.csv`. Hand them out, then delete that file.

Other account commands:

```
pb cli set-role someone@students.ri.edu.sg exco      change a role (also --name, --class, --reg)
pb cli reset-password someone@students.ri.edu.sg     prints a new temporary password
```

(`pb cli ...` is the same as `python -m backend.cli ...`.)

Phones on the same Wi-Fi: run `run.bat lan` and open `http://<this computer's IP>:8000`.
For use around school, host it on a server with HTTPS and set `PB_HTTPS=1` in `.env`.

## Optional: Gemini cloud reader

Off by default; everything is read on your computer. When on, **only** cropped pictures of the offender's and
witness's **name, reg no. and class** go to Google's Gemini. The whole photo, the signature, the incident details,
the prefect's name and the name list are never sent, and the match against the name list still happens here.
If Google can't be reached, the local reader's answer is used.

**PDPA: use a paid key.** Google's free tier uses what it receives to improve its products, lets people read it,
and its terms say not to send personal information. A paid key (a Google Cloud project with billing turned on) is
not used that way. This costs a few cents per thousand slips. The site refuses to use Gemini until
`PB_GEMINI_PAID=1` says the key is a paid one, so a free key can't be used by accident. Check with your teacher
or the school's data protection officer first.

1. In Google AI Studio, create a key in a project that has billing enabled.
2. Put this in `.env`, then restart `run.bat`:
   ```
   PB_CLOUD_READER=gemini
   GEMINI_API_KEY=your-key
   GEMINI_MODEL=gemini-3.5-flash-lite
   PB_GEMINI_PAID=1
   ```
   Several keys? Put them in one line, separated by commas (`GEMINI_API_KEY=keya,keyb`). Calls take turns between
   them, and if one is rate-limited or refused the next is tried.
   To try it with a **free** key before billing is set up, use `PB_GEMINI_PAID=test` instead of `1`. This is for made-up
   names only (never real students): Google's free tier may be read by people and used to improve its products.
   Every slip read in test mode shows a reminder, and Admin says TEST MODE. Switch to `1` with a paid key before real use.
3. Admin → Settings → Slip reader shows "Cloud reader" with what is on.
4. To compare with the local reader on lines you have labelled (Teach the reader): `pb cloudtest`.

## How the slip reader works

No cloud AI is involved. Photos stay on your server.

1. **Find and straighten the slip.** SIFT keypoints on the printed text are matched against a blank template
   (`backend/ocr/templates`) and a homography maps the photo onto it. Folded slips get a separate transform for
   each half. If matching fails, the white paper outline is used instead.
2. **Separate handwriting from print.** Lighting is evened out, then the template's printed ink and any long
   printed lines are subtracted, leaving only pen.
3. **Signature check.** Is there pen in the signing space (below the label, above the line)? Unsigned slips
   are refused unless the prefect confirms they checked it.
4. **Circled type.** Which of Attire / Hair / Electronics Usage / Others has pen around it.
5. **Reg no., class, date, time.** Each field is split into characters and read by a trained classifier
   (HOG features + SVM).
6. **Names and text.** Read by TrOCR if installed (see below), otherwise Tesseract.
7. **Find the student.** Every student in the name list is scored on name, class and reg no. together, so
   a bad reading of one is rescued by the others. The prefect picks from the suggestions or searches.

### Names and text

`pb train` only trains the character model (reg no., class, date, time). Names, location, offence and details
need a whole-word handwriting engine, installed separately:

* **Tesseract** (quick, weaker): install from https://github.com/UB-Mannheim/tesseract/wiki to the default folder, restart `run.bat`.
* **TrOCR** (better): `.venv\Scripts\python -m pip install torch --index-url https://download.pytorch.org/whl/cpu`
  then `.venv\Scripts\python -m pip install -r requirements-trocr.txt`, restart `run.bat`. The first read downloads the model.


#### Word checker

After the engine reads location, offence and details, `backend/ocr/spell.py` checks every word. It
compares the word with the reader's other guesses, a bundled English word list, school words, student
names and words from past bookings, and swaps it only when a real word clearly fits better (e.g.
"belang" -> "belong"). No AI model is involved and nothing leaves the computer. The more bookings are
confirmed, the more it prefers how prefects actually write. The Offence box also suggests known offences.

Word list: [hermitdave/FrequencyWords](https://github.com/hermitdave/FrequencyWords) (OpenSubtitles 2018), CC BY-SA 4.0.

#### Training the reader on prefects' handwriting

The reader (TrOCR) learned from neat handwriting scans. Training it on real phone photos of handwriting,
and then on your own slips, is what makes it good at prefects' writing. Everything runs on the computer
that hosts the site; the trained reader works with or without a graphics card.

1. **Graphics card (optional, ~20x faster training).** With an NVIDIA card, install the CUDA build of
   PyTorch into the project: get the pip command for Windows + CUDA from https://pytorch.org/get-started/locally/
   and run it with `.venv\Scripts\python -m pip install ... --force-reinstall`. `pb finetune` prints `on CUDA` when it's used.
2. **GNHK (do once).** Run `pb gnhk`. It downloads GNHK (about 1 GB) from its Hugging Face mirror,
   huggingface.co/datasets/aryaman27/goodnotes-handwritten-dataset (free, CC BY 4.0: Lee, Chung & Lee, ICDAR 2021),
   and cuts it into lines.
3. **Your slips.** Every slip read saves its line images. Submitted bookings label them automatically;
   exco and teachers check and label more on the **Teach the reader** page. About 1 line in 7 is a test
   line: it's never trained on, and is used to measure accuracy, so those must be checked by a person.
4. **Train:** `pb finetune --gnhk` the first time, then `pb finetune` as more slip lines are labelled.
   It prints the share of characters it gets wrong on test lines before and after, and only keeps the new
   reader if it's better. Restart run.bat to use it.

#### Sentence check

When the reader is unsure between look-alike words ("strike" or "sprite"), a small language model picks the
version of the line that reads like real English, weighed against how close each word is to the handwriting.
It runs on this computer (nothing is sent anywhere); the model downloads once, like TrOCR.

- `PB_LM_MODEL` in `.env`: `distilgpt2` (default, ~350 MB), `Qwen/Qwen2.5-0.5B` (~1 GB, better, slower) or `off`
- `PB_LM_WEIGHT`: how much the sentence counts against the handwriting (default 1.0)
- `pb lmtest "drank a sprite bottle" "drank a strike battle"` shows which line the model finds more natural
- `PB_LM_FUSION`: context while the reader reads each line (default 0 = off)
- `pb evaltext` reads every labelled slip line with each combination of settings and prints which gets the fewest
  characters wrong. Label 10+ lines on the Teach the reader page first.

### Training it (it gets better as you use it)

Every confirmed booking saves the field crops plus the text the prefect confirmed to `data/ocr_dataset`.
That is your training data.

```
python -m backend.ocr.emnist      # once: download EMNIST, 112k real handwritten characters (~560 MB)
python -m backend.ocr.train       # retrain the character model: EMNIST + your slips (+ synthetic and sklearn digits)
```

The training run prints accuracy on held-out characters from your own slips and on the EMNIST test set.
Retrain every few weeks. The server picks up the new model without a restart.

For names, location and details, install the transformer engine and fine-tune it on your slips:

```
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-trocr.txt
python -m backend.ocr.finetune --epochs 8     # after a few hundred confirmed slips
```

`finetune` prints the character error rate before and after on held-out crops and keeps the best model.
Restart the server to use it.

If the slip is reprinted with a different layout, photograph a blank one flat and run
`python -m backend.ocr.calibrate front.jpg back.jpg`, then adjust the boxes in `backend/ocr/layout.py`.

## VWTS rule

Admin → Settings chooses between **3 warnings for the same offence** (default) and **3 warnings for any
offences**. On the 3rd warning a booking is created automatically (*Awaiting slip*), the Teacher IC is emailed,
and the prefect attaches the signed slip from their dashboard. Warnings counted in a booking stop counting.

## Email

Without settings, emails are listed in Admin → Emails only. To send them, copy `.env.example` to `.env`
and fill in the SMTP details (for Gmail/Google Workspace use an app password).

## Layout

```
backend/
  app.py          routes (JSON API under /api) and permissions
  db.py           SQLite schema (data/pb.db)
  auth.py         accounts, password hashing (scrypt), roles
  vwts.py         warning levels
  importers.py    VWTS and duty roster spreadsheets
  mailer.py       outbox + SMTP
  cli.py          admin commands
  ocr/            slip reader: align, ink, chars, train, emnist, textocr, finetune, match, pipeline, dataset
frontend/         index.html, style.css, app.js (no build step)
tests/            python -m pytest tests
data/             created on first run: database, photos, training data, models. Never commit this.
```

## Privacy

`data/` holds student names, offences and slip photos. It's in `.gitignore`. Back it up somewhere the
school approves, and don't put it in a public repository. Bookings and slip photos are visible only to
teacher accounts and to the prefect who made the booking.

## Putting it online
See DEPLOY.md: a free Hugging Face Space for the server, the data saved to your Supabase project's Storage, Vercel optionally in front.
