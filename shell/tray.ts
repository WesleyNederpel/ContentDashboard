import { Menu, Tray, nativeImage } from 'electron';

export interface TrayActions {
  open: () => void;
  checkForUpdates?: () => void;
  quit: () => void;
}

const APP_NAME = 'WesleyNederpel Stream App';

export interface TrayHandle {
  tray: Tray;
  /** Shows a short update status in the tooltip and as a disabled menu line ('' clears it). */
  setUpdateStatus(text: string): void;
}

export function createTray(iconPath: string, actions: TrayActions): TrayHandle {
  const tray = new Tray(nativeImage.createFromPath(iconPath));
  const apply = (status: string): void => {
    tray.setToolTip(status ? `${APP_NAME} - ${status}` : APP_NAME);
    tray.setContextMenu(
      Menu.buildFromTemplate([
        { label: 'Open', click: actions.open },
        { type: 'separator' },
        ...(status ? [{ label: status, enabled: false }] : []),
        ...(actions.checkForUpdates
          ? [{ label: 'Check for updates', click: actions.checkForUpdates }]
          : []),
        { label: 'Quit', click: actions.quit },
      ]),
    );
  };
  apply('');
  tray.on('click', actions.open);
  return { tray, setUpdateStatus: apply };
}
