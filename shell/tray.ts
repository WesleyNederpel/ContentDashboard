import { Menu, Tray, nativeImage } from 'electron';

export interface TrayActions {
  open: () => void;
  checkForUpdates?: () => void;
  quit: () => void;
}

export function createTray(iconPath: string, actions: TrayActions): Tray {
  const tray = new Tray(nativeImage.createFromPath(iconPath));
  tray.setToolTip('WesleyNederpel Stream App');
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: 'Open', click: actions.open },
      { type: 'separator' },
      ...(actions.checkForUpdates
        ? [{ label: 'Check for updates', click: actions.checkForUpdates }]
        : []),
      { label: 'Quit', click: actions.quit },
    ]),
  );
  tray.on('click', actions.open);
  return tray;
}
