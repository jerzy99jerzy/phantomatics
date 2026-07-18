#!/usr/bin/env bash
# One-shot: set your username, rewrite placeholders, push to GitHub (public).
#
# KOLEJNOSC: jesli chcesz przepisac autora commitow z dev@hbcc.local na swoj,
# uruchom NAJPIERW REWRITE_AUTHOR.sh, a dopiero potem ten skrypt. Przepisanie
# historii po publicznym pushu wymaga force-push i psuje istniejace klony.
#
# Usage:  GH_USER=twoj_username bash PUSH_TO_GITHUB.sh
set -euo pipefail

: "${GH_USER:?ustaw GH_USER, np. GH_USER=jan-kowalski bash PUSH_TO_GITHUB.sh}"
GH_EMAIL="${GH_EMAIL:-}"        # opcjonalnie: GH_EMAIL=... dla tozsamosci commitow

echo ">> podmieniam placeholdery HBCC -> ${GH_USER}"
# macOS/BSD sed wymaga argumentu do -i; GNU sed nie. Wykryj wariant.
if sed --version >/dev/null 2>&1; then
  sed -i "s|github.com/HBCC|github.com/${GH_USER}|g" README.md pyproject.toml       # GNU
else
  sed -i '' "s|github.com/HBCC|github.com/${GH_USER}|g" README.md pyproject.toml     # BSD/macOS
fi

if [ -n "${GH_EMAIL}" ]; then
  git config user.name "${GH_USER}"
  git config user.email "${GH_EMAIL}"
fi

git add README.md pyproject.toml
git commit -m "chore: set repository URLs to ${GH_USER}" || echo "(brak zmian do commitu)"

echo ">> weryfikacja: brak danych/sekretow w repo"
if git ls-files | grep -Eq '\.parquet$|\.env$|\.key$|\.pem$'; then
  echo "STOP: repo zawiera dane/sekrety - przerwij i sprawdz .gitignore"; exit 1
fi

echo ">> tworze publiczne repo i wypycham (wymaga GitHub CLI 'gh' zalogowanego)"
if command -v gh >/dev/null 2>&1; then
  gh repo create "${GH_USER}/phantomatics" --public --source=. --remote=origin --push
else
  echo "gh nie znaleziony - reczny push:"
  git branch -M main
  git remote add origin "git@github.com:${GH_USER}/phantomatics.git" 2>/dev/null || \
    git remote set-url origin "git@github.com:${GH_USER}/phantomatics.git"
  echo "   utworz puste repo na github.com (bez README/LICENSE), potem:"
  echo "   git push -u origin main"
fi
echo ">> gotowe. CI ruszy automatycznie z .github/workflows/ci.yml"
