# Media Monitor (news to reel scripts)

Collects Marathi news, sorts each story into six editorial types, judges whether it is
Pro or Anti toward Mahayuti, writes a reel voice-over script for each matching type,
and exports everything to an Excel workbook for review.

Scope: this covers the PRD workflow up to script generation and Excel export.
Video, thumbnail and carousel generation are not included.

## How it works

1. **Collect.** Reads the RSS feeds of ABP Majha and TV9 Marathi, and Lokmat's live
   sitemap of its latest articles (its RSS feeds were thin and days old). Also reads
   Mahasamvad, the state government's official news portal. Instagram
   accounts are read through the official Meta Graph API once it is set up.
2. **Filter.** Keeps stories about Eknath Shinde, Shiv Sena, Mahayuti, the state
   government, Modi and Amit Shah, or their opponents. Farmer, women, scheme and
   project stories are kept when a government angle is present. Others are stored as
   `filtered_out` and never sent to the AI. Kept stories are tagged with the 12 news
   types from the client's keyword sheet, such as Government Decisions or Thane & Mumbai.
3. **De-duplicate.** The same report from two outlets is marked `duplicate` and skipped.
   Follow-up stories about the same event share a story group ID.
4. **Classify and write.** One AI call per story (Gemini by default) returns the six-type labels with
   confidence and evidence quotes, the Pro/Anti/Neutral stance, fact-check flags,
   and one Marathi script per matched type. Each script has a thumbnail title, the
   voice-over and optional footage notes, written in the style of the client's
   reference scripts.
5. **Export.** Writes `output/media_monitor_<date>_<time>.xlsx`.

## Script style: the reference scripts

The client's sample scripts are stored in `config/style_examples/`, one file per type.
Every AI request includes them as style examples, so the scripts follow the same
hooks, short exclamatory lines, figure lists and closing slogans. The model is not
retrained. To improve the style, add more approved scripts to these files using the
same `## Example` format. `modi_amit_shah.md` has no examples yet.

The examples teach tone only. The facts in every script come from the news story.

## The six types

From the client's reference reel sheets:

| Type | Excel column |
|---|---|
| Controversy / Criticism | Controversy / Criticism Script |
| Heroic | Heroic Script |
| Family & Emotional | Family & Emotional Script |
| Farmers & Women (शेतकरी आणि महिला) | Farmers & Women Script |
| Schemes & Development (योजना आणि विकास) | Schemes & Development Script |
| Modi & Amit Shah | Modi & Amit Shah Script |

Stance is a separate column. **Pro** means in favour of Eknath Shinde, Shiv Sena, BJP or the
Mahayuti alliance. **Anti** means against them. **Neutral** means plain reporting.

## Setup (once)

```
cd media_monitor
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

Open `.env` and set `GEMINI_API_KEY` to your Gemini API key. To create one, sign in at
https://aistudio.google.com/ with a Google account and choose "Get API key". Turn on
billing in AI Studio to use the paid tier. On the free tier, Google may use the
prompts to improve its products.

### Choosing the AI provider

`config/settings.yaml` sets `ai.provider` to `gemini` (default) or `claude`. The model
for each is set in the `gemini:` and `claude:` sections. Claude needs
`ANTHROPIC_API_KEY` in `.env` instead. Both use the same instructions and style
examples, so you can run the same stories through each and compare.

## Running

Double-click `run.bat`, or run:

```
.venv\Scripts\python run.py              # collect, analyse, export
.venv\Scripts\python run.py collect      # only fetch news
.venv\Scripts\python run.py analyze      # only classify and write scripts
.venv\Scripts\python run.py export       # only write the Excel file
.venv\Scripts\python run.py status       # counts per source and status
.venv\Scripts\python run.py export --days 3 --all-stories
```

Stories are stored in `data/monitor.db`, so each run only processes new stories.
Stories whose AI call failed are retried on the next run.

To run automatically, add `run.bat` to Windows Task Scheduler, for example every
3 hours.

## Scripts in Google Sheets, three times a day

At 09:00, 14:00 and 18:00 India time, GitHub Actions runs `run.py daily` on GitHub's
servers, so no computer needs to be on (see "Running in the cloud" below). Each run:

1. Collects the latest news from all sources.
2. Writes scripts, 12 stories at a time, using only stories from the last 36 hours,
   until there are enough fresh scripts (at most 60 stories a run). Stories whose
   headline shows a leader helping people, Eknath Shinde or good news are read first,
   and quarrels last (`priority:` in `config/keywords.yaml`). Only scripts
   written with the current prompt and brief are used.
3. Picks 8 scripts: up to 3 places are kept for heroic scripts, at most 1 is a
   controversy script (`min_per_type` and `max_per_type`), and the rest are spread
   across the other types, one per story, highest confidence first, within the word
   limit. A script or story delivered in an
   earlier run is never delivered again.
4. Adds them to the top of the "Daily Scripts" tab of the Google Sheet, numbered 1-8
   with the run's date and time, and adds a line to the "Run Log" tab.
5. Saves the same 8 scripts to `output/scripts_<date>_<time>.xlsx` as a backup.

If fewer than 8 fresh scripts exist (a quiet news day, or little besides controversy), it delivers what it has and
the Run Log says so. If the Google Sheet cannot be reached, the scripts are kept for
the next run and the Excel backup is still written. A second start for the same run
time is skipped; `run.py daily --force` runs it again. All of these numbers are in the `daily:` section of
`config/settings.yaml`.

### Google Sheet setup (once)

The program writes to the sheet through a Google "service account", a robot account
that you share the sheet with.

1. Open https://console.cloud.google.com/ and create a project (any name).
2. In "APIs & Services" > "Library", enable **Google Sheets API**.
3. In "APIs & Services" > "Credentials", choose "Create credentials" >
   "Service account". Give it a name and finish.
4. Open the new service account > "Keys" > "Add key" > "Create new key" > JSON.
   A file downloads. Save it as `config/google_service_account.json`.
5. Create a Google Sheet. Click "Share" and add the service account's e-mail address
   (shown in the console, ending in `iam.gserviceaccount.com`) as **Editor**.
6. Paste the sheet's link into `config/settings.yaml` under
   `google_sheet:` > `spreadsheet:`.
7. Check the connection: `.venv\Scripts\python run.py sheet-test`

Keep the JSON key private: anyone with it can edit the sheets shared with it.

### Running in the cloud (GitHub Actions)

The file `.github/workflows/daily.yml` tells GitHub to run the job at 09:00, 14:00 and
18:00 India time, each with a second try 40 minutes later that does nothing if the
first one delivered. GitHub can start scheduled runs 5 to 30 minutes late when it is busy.

1. Put this `media_monitor` folder in a **private** GitHub repository.
2. In the repository, open Settings > Secrets and variables > Actions and add three
   repository secrets:
   - `GEMINI_API_KEY`: the Gemini key.
   - `GOOGLE_SERVICE_ACCOUNT_JSON`: the whole content of the Google key file.
   - `GOOGLE_SHEET_URL`: the link of the Google Sheet.
3. Open the Actions tab > "Daily scripts" > "Run workflow" to test it once.

Each run saves its database to `state/monitor.db` in the repository, so the next run
knows which scripts were already delivered. GitHub refuses files over 100 MB, so each
run first clears article text older than 7 days and unused stories older than 60 days
(`storage:` in settings.yaml); scripts are always kept. The day's Excel copy is kept for 30 days
under the run's "Artifacts". If a run fails, GitHub e-mails the repository owner.

Local runs use `data/monitor.db`, which stays on your computer and is separate from
the cloud. `setup_daily_task.ps1` (a Windows Task Scheduler alternative) is no longer
needed; do not use both, or the sheet gets two sets of scripts a day.

## Admin dashboard

`dashboard/streamlit_app.py` is a web page for the admin:

- **Scripts tab.** All scripts from the Google Sheet (scheduled runs and trending
  topics), filtered by dates, type, trending topic, run time and a text search. Each
  script has a copy button and its sources. The filtered list downloads as CSV.
- **Generate from a trending topic.** The admin types any topic and clicks Generate.
  The AI (1) picks the collected stories about it from the last 4 days, (2) searches
  the web with Google Search for current facts, and (3) writes 10 scripts in the same
  style and with the same accuracy rules as the scheduled scripts. They are saved to
  the "Topic Scripts" tab with their source links. The same is available on the
  command line: `run.py topic "Delimitation bill"`. Settings: `topic:` in settings.yaml.

It is hosted free on Streamlit Community Cloud (share.streamlit.io), from this GitHub
repository: main file `dashboard/streamlit_app.py`, packages in
`dashboard/requirements.txt`. Its secrets (app Settings > Secrets) are:

```toml
GEMINI_API_KEY = "..."
GOOGLE_SHEET_URL = "https://docs.google.com/spreadsheets/d/..."
ADMIN_PASSWORD = "a password for the admin"
GOOGLE_SERVICE_ACCOUNT_JSON = '''
{ the whole content of the Google key file }
'''
```

To run it on your computer: `.venv\Scripts\streamlit run dashboard/streamlit_app.py`
(it uses `.env` and `config/google_service_account.json`).

## Rule: positive scripts only

Every script must make Eknath Shinde, Shiv Sena and the Shiv Sena-Mahayuti government
look good, with Shinde saheb and the government at the centre (not another minister
or MLA). The AI rates the tone of each script, and only positive scripts are kept.
A story that is critical of Shinde, Shiv Sena, BJP or Mahayuti (including protests and
complaints against the government) gets no script, even if a Mahayuti response is
reported. It is listed on the "Skipped stories" sheet instead.

## The Excel workbook

- **Stories.** One row per story. Traceability columns come first: ID, headline, source,
  link, times, keywords and group. Evidence columns follow: summary, metrics, stance, types,
  confidence and evidence quotes. Then come the six script columns, where a blank cell
  means the type does not apply. Last are review columns for the editor to fill in.
- **Scripts.** One row per story and type, with word count, estimated seconds and a
  length check. This sheet is easier to filter.
- **Skipped stories.** Critical stories with no Mahayuti response, which got no script.
- **Collection log.** The result of each source on each run, including errors.

## Changing settings

- `config/sources.yaml` lists the sources and feeds. Set `enabled: false` to skip one.
  For Lokmat, `skip_sections` lists URL sections that are never fetched (films, cricket
  and similar), and `max_articles_per_run` caps how many new article pages are read.
- `config/keywords.yaml` holds the keyword filter terms and the 12 news types from
  "Eknath Shinde Keywords.xlsx", with Marathi equivalents of the English phrases.
- `config/style_examples/` holds the reference scripts for each type.
- `config/settings.yaml` sets the model, effort, script length, speaking pace, category
  definitions and stance rule. The script length is 50 to 90 words
  (`min_words`, `max_words`), a 60-second reel.
- `config/script_brief.md` is the client's style brief: hook, dialogue style, call to
  action and what to avoid. The AI follows it for every script.

## Instagram setup (optional)

Instagram does not allow scraping. The official route is the Meta Graph API
"Business Discovery" feature. It needs:

1. An Instagram Business or Creator account of your own, linked to a Facebook Page.
2. A Meta developer app with the `instagram_basic` and `pages_show_list` permissions.
3. A long-lived access token and your Instagram user ID, saved in `.env` as
   `META_ACCESS_TOKEN` and `META_IG_USER_ID`.

It has these limits:

- Only Business or Creator accounts can be read. A personal account returns an error,
  which is shown in the Collection log.
- Likes and comments are available. Views of other accounts' reels are not.
- Only the caption text is available, not the spoken words in a reel.

## Accuracy safeguards

The AI is instructed to use only facts in the source text and to attribute every
allegation to the person who made it. It must not invent numbers or views. Risky stories
are flagged with "Needs fact check" and risk flags, and so is a script that names
Shinde when its news story does not. All scripts are drafts until a
reviewer approves them.
