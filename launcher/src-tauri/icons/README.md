# Icons (placeholder)

These are placeholder icons (a ball on a teal square) generated so that `tauri build` works out of the box.
To replace them with real artwork, from `launcher/`:

```sh
npx tauri icon path/to/artwork-1024x1024.png
```

That rewrites every file here (`icon.icns`, `icon.png`, `32x32.png`, `128x128.png`, `128x128@2x.png`, and others that `tauri.conf.json` may list).
