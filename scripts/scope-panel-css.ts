/**
 * The live panel's stylesheet, made safe to load next to the app's own: the page-level rules
 * (fonts, `*`, body) are dropped, the `:root` colours move onto `.live-screen`, and everything
 * else is nested under it (native CSS nesting, Chrome 120+).
 */
export function scopePanelCss(css: string): string {
  let rest = css.replace(/\/\*[\s\S]*?\*\//g, '');
  rest = rest.replace(/@font-face\s*\{[^}]*\}/g, '');
  let vars = '';
  rest = rest.replace(/:root\s*\{([^}]*)\}/, (_m, body: string) => {
    vars = body.trim();
    return '';
  });
  rest = rest.replace(/(^|\})\s*\*\s*\{[^}]*\}/g, '$1');
  rest = rest.replace(/(^|\})\s*body\s*\{[^}]*\}/g, '$1');
  rest = rest.replace(/#view\b/g, '.live-view');
  return `.live-screen {\n${vars}\n  color: var(--text);\n  font-size: 15px;\n  line-height: 1.5;\n${rest.trim()}\n}\n`;
}
