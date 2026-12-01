# BAAYAN Auto News: Setup

## 1. Upload
Upload ALL files to your GitHub repo (replace old ones). Make sure the hidden `.github/workflows/news.yml` is uploaded too. Repo must be **public**.
Then: Settings > Actions > General > Workflow permissions > **Read and write permissions**.

## 2. Secrets (Settings > Secrets and variables > Actions)
Already set: `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`
Add for posting (until then, posting is skipped, nothing breaks):
- `FB_PAGE_TOKEN`: long-lived Page access token
- `FB_PAGE_ID`: Facebook Page ID
- `IG_USER_ID`: Instagram Business account ID (must be linked to the Page)

## 3. Get the Facebook/Instagram values
1. developers.facebook.com > Create App (type Business). Add use case for Pages and Instagram.
2. Instagram must be a Professional (Business) account linked to your Facebook Page.
3. Graph API Explorer > select your app > permissions: `pages_show_list`, `pages_manage_posts`, `pages_read_engagement`, `instagram_basic`, `instagram_content_publish`, `business_management` > Generate token.
4. Convert to long-lived user token, then call `GET /me/accounts`: the Page `access_token` returned is non-expiring. That is `FB_PAGE_TOKEN`; the Page `id` is `FB_PAGE_ID`.
5. `GET /{FB_PAGE_ID}?fields=instagram_business_account` gives `IG_USER_ID`.
(While the app is in Development mode it works for you as admin. No app review needed for your own page.)

## 4. Run
Actions tab > Baayan News Pipeline > Run workflow. After that it runs every 4 hours.

## How it works
collector.py (feeds) > writer.py (Bangla via Gemini/Groq/OpenRouter) > card_generator.py (JPEG cards) > commit > poster.py (FB + IG).

## Settings you may change
- Run frequency: `cron` in news.yml
- Posts per run: `POSTS_PER_RUN` in news.yml (default 2, round-robin across Tech/AI/Business/Sports)
- Feeds / items per category: top of collector.py (`FEEDS`, `MAX_PER_CATEGORY`)
- Status label: "অনিশ্চিত" if the title has rumor words (reportedly, leak, may...), else "নিশ্চিত"
- Only news from the last 24 hours is posted.

## If something fails
Open the failed run in Actions, copy the red error text and send it to Claude.

## v2 upgrade notes
- New: collector reads the full article (trafilatura). Writer scores usefulness 0-10 and skips stories below 6, validates numbers against the article, retries once with feedback, then runs a Bangla polish pass. Gemini runs first.
- New cards: BAAYAN brand kit, 1080x1350, text auto-shrinks to fit.
- Caption: headline, what happened, "কেন জানবেন", "আপনি যা করতে পারেন", status, source.
- Tuning: `MIN_SCORE` in writer.py (raise to 7 for fewer, better posts); `MAX_PER_CATEGORY` in collector.py; `POSTS_PER_RUN` in news.yml.
- Old drafts/cards stay as they are and roll off. Optional: empty data/drafts.json for a clean start.
