# WesleyNederpel Stream App

Windows desktop shell (Electron) that will host the stream credits/chat engine and the clip engine behind one dashboard.

- `npm run build` builds `out/shell/main.js` and `out/ui/`
- `npm start` builds and runs the app (tray icon: Open / Quit; closing the window hides it)
- `npm test` runs the tests (Node type stripping, no transpile step)

`npm install` downloads the Electron binary through the `postinstall` script (`install-electron`). Auto-start at login is only registered in the packaged app.

Releases: replace `OWNER_PLACEHOLDER` in the `repository` URL of `package.json` with the GitHub username before the first release (electron-builder reads owner/repo from there). Push a tag `v*` and `.github/workflows/release.yml` publishes the unsigned NSIS installer, its `.blockmap` and `latest.yml` to a GitHub Release.
