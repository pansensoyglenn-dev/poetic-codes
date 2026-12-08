name: Fix site
# Put this file in the poetic-codes repo. The articles are in this same repo
# (pansensoyglenn-dev.github.io/poetic-codes is served from it), so no second checkout.
on:
  workflow_dispatch:
    inputs:
      write:
        description: "true = write and commit files, false = dry run only"
        default: "false"
      site:
        description: "Main site"
        default: "https://poetic-codes.vercel.app"
      old_host:
        description: "Hosts to remove from canonical tags, comma separated (add your blogspot host)"
        default: "poetic-codes.pages.dev,blogspot.com"
      unlink_broken:
        description: "true = remove links to pages that do not exist (recommended)"
        default: "true"
      bytes_site:
        description: "Optional: send missing Python lesson links to this site, e.g. https://poetic-bytes.vercel.app (check the pages exist there first)"
        default: ""
permissions:
  contents: write
jobs:
  fix:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Run
        run: |
          FLAG=""
          if [ "${{ github.event.inputs.write }}" = "true" ]; then FLAG="--write"; fi
          if [ "${{ github.event.inputs.unlink_broken }}" = "true" ]; then FLAG="$FLAG --unlink-broken"; fi
          python scripts/fix_site.py $FLAG --from-dir . \
            --site "${{ github.event.inputs.site }}" \
            --old-host "${{ github.event.inputs.old_host }}" \
            --bytes-site "${{ github.event.inputs.bytes_site }}" | tee fix_out.txt
          cat fix_out.txt >> "$GITHUB_STEP_SUMMARY"
          rm -f fix_out.txt
      - name: Hide thin sections from the public menu (app.js)
        if: ${{ github.event.inputs.write == 'true' }}
        run: python scripts/patch_app_js.py app.js
      - name: Commit
        if: ${{ github.event.inputs.write == 'true' }}
        run: |
          git config user.name "github-actions"
          git config user.email "actions@github.com"
          git add -A
          git diff --cached --quiet && echo "nothing to commit" && exit 0
          git commit -m "Fix site: sitemap, category pages, canonicals"
          for i in 1 2 3; do git pull --rebase origin main && git push && break || sleep 5; done
