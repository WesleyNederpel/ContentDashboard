const SCREENS = [
  'Home',
  'Live',
  'Review',
  'Activity',
  'Videos & Posting',
  'Stats',
  'Library',
  'Settings',
] as const;

const sidebar = document.getElementById('sidebar')!;
const content = document.getElementById('content')!;

const buttons = new Map<string, HTMLButtonElement>();
const panels = new Map<string, HTMLElement>();

function show(name: string): void {
  for (const [key, button] of buttons) {
    button.classList.toggle('active', key === name);
    button.setAttribute('aria-current', key === name ? 'page' : 'false');
  }
  for (const [key, panel] of panels) panel.hidden = key !== name;
}

for (const name of SCREENS) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = name;
  button.addEventListener('click', () => show(name));
  sidebar.append(button);
  buttons.set(name, button);

  const panel = document.createElement('section');
  panel.className = 'panel';
  const title = document.createElement('h1');
  title.textContent = name;
  panel.append(title);
  content.append(panel);
  panels.set(name, panel);
}

show(SCREENS[0]);
