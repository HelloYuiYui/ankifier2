@echo off
rem Updates Ankifier to the latest main branch, rebuilds it, and starts it.
rem Usage: double-click start.cmd, or run it from a terminal (Windows).
setlocal

rem .env is read from the working directory, so always run from the repo root.
cd /d "%~dp0.."

for %%T in (git node pnpm poetry) do (
	where %%T >nul 2>&1 || (
		echo.
		echo [ankifier] '%%T' is not installed ^(or not on your PATH^). See the README for setup.
		goto :fail
	)
)

echo.
echo [ankifier] Fetching the latest version...
git update-index -q --refresh >nul 2>&1
rem Switching branches or pulling over local edits would either fail halfway or
rem mix them into main, so stop before touching anything.
git diff-index --quiet HEAD -- || (
	echo.
	echo [ankifier] You have local changes to tracked files. Commit or discard them, then run this again.
	goto :fail
)
git fetch origin main || goto :fail
git checkout main || goto :fail
git pull --ff-only origin main || (
	echo.
	echo [ankifier] Could not fast-forward main to origin/main. Your local main has commits that aren't on GitHub.
	goto :fail
)

rem pnpm and poetry are .cmd shims on Windows: without "call", this script
rem would end after the first one finishes.
echo.
echo [ankifier] Installing web dependencies...
call pnpm install --frozen-lockfile || goto :fail

echo.
echo [ankifier] Building the web app...
call pnpm build || goto :fail

echo.
echo [ankifier] Installing Python dependencies...
call poetry install --only main || goto :fail

if not exist .env (
	echo.
	echo [ankifier] Warning: no .env file found. Card generation and audio need your API keys in .env.
)

echo.
echo [ankifier] Starting Ankifier. Make sure Anki is open. Press Ctrl+C to stop.
echo [ankifier] Open the http:// address shown below in your browser.
call poetry run ankifier
goto :end

:fail
echo.
echo [ankifier] Stopped because of the error above.
:end
rem Keeps the window open when the script was double-clicked.
pause
endlocal
