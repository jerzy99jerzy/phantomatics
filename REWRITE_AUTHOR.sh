#!/usr/bin/env bash
# Rewrite the author/committer of ALL commits from the placeholder identity to
# yours, BEFORE the first public push. Run this ONCE, before PUSH_TO_GITHUB.sh.
#
# Usage:  NEW_NAME="Jan Kowalski" NEW_EMAIL="jan@example.com" bash REWRITE_AUTHOR.sh
#
# Note: this rewrites history, so it must happen before anyone clones the repo.
# After a public push it would require a force-push and break existing clones -
# which is exactly why it belongs here, pre-push.
set -euo pipefail

: "${NEW_NAME:?ustaw NEW_NAME, np. NEW_NAME=\"Jan Kowalski\"}"
: "${NEW_EMAIL:?ustaw NEW_EMAIL, np. NEW_EMAIL=jan@example.com}"
OLD_EMAIL="${OLD_EMAIL:-dev@hbcc.local}"

echo ">> obecni autorzy:"
git log --format='  %an <%ae>' | sort -u

echo ">> przepisuje ${OLD_EMAIL} -> ${NEW_NAME} <${NEW_EMAIL}>"

# git filter-repo jest preferowany, jesli jest zainstalowany (szybszy, rekomendowany)
if command -v git-filter-repo >/dev/null 2>&1; then
  git filter-repo --force --email-callback "
    return b'${NEW_EMAIL}' if email == b'${OLD_EMAIL}' else email
  " --name-callback "
    return b'${NEW_NAME}' if name == b'HBCC' else name
  "
else
  # fallback bez zaleznosci - dziala wszedzie
  FILTER_BRANCH_SQUELCH_WARNING=1 git filter-branch -f --env-filter "
    if [ \"\$GIT_COMMITTER_EMAIL\" = \"${OLD_EMAIL}\" ]; then
      export GIT_COMMITTER_NAME=\"${NEW_NAME}\"
      export GIT_COMMITTER_EMAIL=\"${NEW_EMAIL}\"
    fi
    if [ \"\$GIT_AUTHOR_EMAIL\" = \"${OLD_EMAIL}\" ]; then
      export GIT_AUTHOR_NAME=\"${NEW_NAME}\"
      export GIT_AUTHOR_EMAIL=\"${NEW_EMAIL}\"
    fi
  " -- --all
  # filter-branch zostawia backup w refs/original - usun, zeby nie mieszal
  git for-each-ref --format='%(refname)' refs/original/ | xargs -r -n1 git update-ref -d
fi

# ustaw tez tozsamosc dla przyszlych commitow
git config user.name "${NEW_NAME}"
git config user.email "${NEW_EMAIL}"

echo ">> po przepisaniu:"
git log --format='  %an <%ae>' | sort -u
echo ">> gotowe. Teraz mozesz uruchomic PUSH_TO_GITHUB.sh"
