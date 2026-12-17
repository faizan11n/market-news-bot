# market-news-bot
# Market News Alerts: setup (all from a browser, free)

## 1. Create the Telegram bot
1. Install Telegram. Search **@BotFather** (blue tick), send `/newbot`, follow the steps.
2. Copy the **token** it gives you. Keep it private.
3. Open your new bot and send it `hi`.
4. In a browser open `https://api.telegram.org/bot<TOKEN>/getUpdates`
   (replace `<TOKEN>`). Copy the number in `"chat":{"id": ...}`.

## 2. Put it on GitHub
1. Sign up at github.com and create a **public** repository (public gets free run time).
2. **Add file > Upload files**: upload `news_bot.py`.
3. **Add file > Create new file**, name it `.github/workflows/news.yml`, paste the contents of `news.yml`.
4. **Settings > Secrets and variables > Actions > New repository secret**, add:
   - `TELEGRAM_TOKEN`
   - `TELEGRAM_CHAT_ID`

   Never write the token inside a file.

## 3. Start
**Actions** tab > **Market news alerts** > **Run workflow**.
You should get "News bot is running" on Telegram. It then repeats automatically.
In the run log, each source shows `OK` or `FAIL`.

## Customise (top of news_bot.py)
- `FEEDS` is set up for gold, BTC, ETH, SOL, Nifty, dollar, US data, RBI/SEBI
- `WATCHLIST = ["Reliance", "TCS"]` to add stocks (every match rings)
- `IMPORTANT` words that make your phone ring
- `MAX_PER_CATEGORY` for more or fewer headlines (extra ones are skipped)

## Know the limits
- News arrives with a delay, often 10 to 30 minutes. Do not use it for split-second trades.
- GitHub can delay or skip scheduled runs, and may pause them after long inactivity.
- A public repo shows your code and watchlist to others (not your secrets).
- Headlines can be wrong. Confirm before you trade. This is not financial advice.
