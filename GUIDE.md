# BAAYAN book-video pipeline: step-by-step guide

Book: As a Man Thinketh (James Allen, public domain). Goal: one Bangla Reel per day, posted to Instagram and Facebook automatically.

## What is in the zip
| File | Job |
|---|---|
| book_common.py | Settings, cuts the book into episodes, builds captions |
| book_writer.py | Gemini writes the Bangla script for the next episode, code validates it |
| voice.py | Free Bangla voice (edge-tts first, gTTS as backup) |
| book_reel.py | Builds the 1080x1920 video: frames, voice, fades, progress bar |
| book_poster.py | Posts the Reel to Instagram and Facebook |
| requirements.txt | Your old list plus edge-tts and gTTS (replaces the old file) |
| data/book/config.json | Voice, speed, end-screen CTA. Edit this on GitHub, no code needed |
| .github/workflows/book_voice_test.yml | Makes voice samples so you can choose a voice |
| .github/workflows/book_test.yml | Builds ONE Reel for you to download. Posts nothing |
| .github/workflows/book.yml | The daily pipeline (write, build, post, save state) |

Your news files are not touched. They just stop running when you turn off their cron jobs.

## PART A: today

### Step 1. Get the book text (5 min)
1. Open https://www.gutenberg.org/ebooks/4507 and check that the title is "As a Man Thinketh" by James Allen. If not, search the title on gutenberg.org.
2. Click "Plain Text UTF-8" and save the file.
3. Rename it exactly: as_a_man_thinketh.txt

### Step 2. Upload everything to your repo (10 min)
1. Unzip baayan-book-upgrade.zip.
2. Put as_a_man_thinketh.txt into the data/book folder (next to config.json). You can delete PUT_BOOK_TEXT_HERE.txt.
3. GitHub, repo baayan-news, "Add file", "Upload files". Drag in ALL the unzipped contents (the .py files, requirements.txt, the data folder and the .github folder).
   - The .github folder is hidden on Mac. Press Cmd+Shift+. in Finder to see it.
   - If the web page refuses a folder, create the files one by one with "Add file", "Create new file" and type the path (for example .github/workflows/book.yml), then paste the code.
4. Commit directly to main.
5. Open the Actions tab. You should see 3 new workflows: Book voice test, Book test, Baayan Book Pipeline.

### Step 3. Choose the voice (10 min)
1. Actions, "Book voice test", Run workflow.
2. When it is green, open the run, scroll to Artifacts, download voice-samples, unzip and listen to every mp3.
3. Pick the best one. Names: bn-BD-NabanitaNeural (female), bn-BD-PradeepNeural (male), bn-IN-TanishaaNeural, bn-IN-BashkarNeural.
4. Open data/book/config.json on GitHub, click the pencil, change "voice", commit. Optional: "rate": "-8%" makes it slower, "+5%" faster.
5. If every sample says FAIL in the log, copy the log lines to me. Do not continue until a voice works.

### Step 4. Build your first test video (10 min)
1. Actions, "Book test", Run workflow (leave episode empty).
2. Wait 6 to 10 minutes. When it is green, download the artifact "book-reel" and open it on your phone.
3. Check and write down for me:
   - Is the voice clear? Any words said wrongly?
   - Is the on-screen text readable and not cut off?
   - Length (should be about 35 to 55 seconds)
   - Is the idea correct and useful? Does the example make sense?
   - Does the end screen look right?
4. The artifact also has data/book_episodes.json with the written script, so you can read what the AI wrote.
5. Send me your notes. I fix what is wrong tonight. We do not post anything until this video is something you would be proud to post.

## PART B: tomorrow

### Step 5. Dry run (5 min)
Actions, "Baayan Book Pipeline", Run workflow, dry_run = true. Open the log. At the end you should see "[DRY RUN] Would post ep01 ... to IG FB" and the caption.

### Step 6. First real post (10 min)
1. Run the same workflow with dry_run = false.
2. Watch the log for these lines: "[IG] Posted reel ..." and "[FB] Posted reel ...".
3. Check your Instagram and Facebook pages. Instagram can take a few minutes to show it.
4. If you see an error, copy the lines that start with [IG ...] or [FB ...] and send them to me. Likely causes:
   - Facebook error code 10 or 200: the token is missing a permission. Page Reels may also need the publish_video permission. Regenerate the token with it and update the FB_PAGE_TOKEN secret.
   - Instagram "direct upload did not work": the code then tries a backup route automatically. That route uses a branch named reels in your repo, which is normal.

### Step 7. Turn on the daily schedule (10 min)
1. cron-job.org. Copy your existing news job.
2. Change only the URL: replace news.yml with book.yml. The URL ends with .../actions/workflows/book.yml/dispatches. Keep the same method (POST), headers and body ({"ref":"main"}).
3. Schedule: once a day. A good start is 8:00 PM Asia/Dhaka, when young people are online. You can change it later.
4. Disable (do not delete) the news jobs so you can switch back.
5. Safety: the pipeline will not post twice within 10 hours, even if cron fires twice.

### Step 8. Next-day check
- Actions shows a green run and a new post is live.
- A red run means GitHub emails you. Check GitHub, Settings, Notifications, Actions: "Send notifications for failed workflows only" should be on.

## How it behaves
- 1 Gemini call per day (2 if the first answer is rejected). Uses your existing two keys and fallback logic.
- The script must pass checks: Bangla voice with no English letters and no digits, an example that starts with ধরুন, and a quote only if it is word-for-word in the book. Failed scripts are retried. After 3 failed runs an episode is skipped so the series never stalls.
- Posted state is saved after each platform, so a crash never causes a double post.
- Roughly 30 episodes, about one month of daily Reels.

## Later: the Nivanto end screen
In data/book/config.json set "cta_mode":
- "follow": every video ends with "follow BAAYAN" (default, use for now)
- "rotate": every 4th video ends with the Nivanto message (change with "cta_every")
- "nivanto": every video
- "custom": your own text in cta_custom_voice and cta_custom_screen

Use "rotate" only after you have a few videos live and the reach looks real.

## What was and was not tested
Tested here: book cutting, script validation, video build (with a placeholder voice), the posting logic (against a simulated Meta API), the backup hosting route, the double-post guard, dry run.
NOT tested here (no internet access for these): the real Bangla voices, live Gemini output, and the real Instagram and Facebook Reel upload. These are what Step 3, 4 and 6 check. Expect to fix something small in each.
