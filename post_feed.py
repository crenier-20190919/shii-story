name: 商品フィード投稿

on:
  schedule:
    # 毎日 18:45(日本時間)に起動し、19:58 まで待ってから投稿する
    - cron: "45 9 * * *"
  workflow_dispatch:
    inputs:
      force:
        description: "休みの日・投稿済みでも投稿する(テスト用)"
        type: boolean
        default: false

permissions:
  contents: write

concurrency:
  group: story
  cancel-in-progress: false

jobs:
  post:
    runs-on: ubuntu-latest
    steps:
      - name: 19:58(日本時間)まで待つ
        if: github.event_name == 'schedule'
        run: |
          target=$(TZ=Asia/Tokyo date -d "19:58" +%s)
          now=$(date +%s)
          if [ "$now" -lt "$target" ]; then
            echo "$(( (target - now) / 60 ))分待ちます"
            sleep $(( target - now ))
          fi

      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - run: pip install pillow

      - name: 商品を投稿
        env:
          IG_TOKEN: ${{ secrets.IG_TOKEN }}
          FORCE: ${{ inputs.force }}
        run: python post_feed.py

      - name: 投稿済みを記録
        run: |
          if [ -n "$(git status --porcelain feed_state.json)" ]; then
            git config user.name "story-bot"
            git config user.email "story-bot@users.noreply.github.com"
            git add feed_state.json
            git commit -m "feed posted $(TZ=Asia/Tokyo date +%F)"
            git pull --rebase
            git push
          fi
