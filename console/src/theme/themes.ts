/**
 * The design tokens of the console, as named themes. Every color in the CSS is one of these
 * custom properties. "Bob Dark" is the default.
 *
 * Bob Dark comes from IBM Bob's VS Code theme (bob-extension/assets/themes/bob-theme.json,
 * "Bob Theme") and the Bob chat webview CSS. Bob defines no light theme, so "Bob Light" is
 * derived: IBM Carbon white and gray 10 with Carbon blue, and the blue-to-purple gradient of
 * the Bob Shell banner (#0f62fe to #a56eff).
 */

export interface Theme {
  id: string;
  label: string;
  scheme: "dark" | "light";
  /** Derived themes are not part of Bob's own sources. */
  derived: boolean;
  tokens: Record<string, string>;
}

export const bobDark: Theme = {
  id: "bob-dark",
  label: "Bob Dark",
  scheme: "dark",
  derived: false,
  tokens: {
    "bg-page": "#141720", // editor.background
    "bg-panel": "#202432", // sideBar.background
    "bg-deep": "#0d1221", // panel.background
    "bg-raised": "#1c2439", // editorWidget.background
    "bg-input": "#293045", // input.background
    "bg-code": "#293045", // inline code, chips and chart tracks
    "bg-hover": "#23324f", // list.hoverBackground
    "bg-selection": "#1f3867", // list.activeSelectionBackground
    "bg-tab": "#242936", // editorGroupHeader.tabsBackground
    "btn-primary": "#163d9c", // button.background
    "btn-primary-hover": "#1a45b1", // button.hoverBackground
    "btn-secondary": "#253452", // button.secondaryBackground
    "btn-secondary-hover": "#1f3867", // button.secondaryHoverBackground
    "btn-text": "#ffffff",
    focus: "#4589ff", // focusBorder
    link: "#4589ff", // textLink.foreground
    "link-strong": "#78a9ff", // a link on a hover or tab background (Carbon blue 40)
    text: "#cccccc", // foreground
    "text-strong": "#ffffff",
    "text-muted": "#a6a6a6", // input.placeholderForeground
    border: "#2a3347", // notifications.border
    "border-strong": "#393f54", // editorHoverWidget.border
    "status-bar": "#192d52", // statusBar.background
    "status-bar-text": "#ffffff",
    "status-bar-hover": "#ffffff1f",
    "status-good": "#23d18b", // the health dot on the status bar
    "status-warn": "#cca700",
    "status-bad": "#f48771",
    accent: "#8a68bd", // statusBarItem.remoteBackground
    "accent-from": "#4589ff",
    "accent-to": "#8a68bd",
    info: "#75beff", // editorInfo.foreground
    error: "#f48771", // editorError.foreground
    warning: "#cca700", // editorWarning.foreground
    success: "#23d18b", // terminal.ansiBrightGreen
    "success-soft": "#81b88b", // gitDecoration.addedResourceForeground
    "deleted-soft": "#c74e39", // gitDecoration.deletedResourceForeground
    "modified-soft": "#e2c08d", // gitDecoration.modifiedResourceForeground
    "diff-add-bg": "#9bb95533", // diffEditor.insertedTextBackground
    "diff-del-bg": "#ff000033", // diffEditor.removedTextBackground
    "user-bubble": "rgba(120, 169, 255, 0.2)", // Bob webview --user-request
    badge: "#4d4d4d", // badge.background
    shadow: "#0000005c", // widget.shadow
    overlay: "#00000099", // behind a dialog
    logo: "#ffffff", // the Bob logo is drawn white (activityBar.foreground)
  },
};

export const bobLight: Theme = {
  id: "bob-light",
  label: "Bob Light",
  scheme: "light",
  derived: true,
  tokens: {
    "bg-page": "#ffffff", // Carbon white
    "bg-panel": "#f4f4f4", // Carbon gray 10
    "bg-deep": "#ffffff",
    "bg-raised": "#ffffff",
    "bg-input": "#ffffff", // Carbon field on a gray 10 layer
    "bg-code": "#e0e0e0", // Carbon gray 20
    "bg-hover": "#e8e8e8", // Carbon gray 10 hover
    "bg-selection": "#d0e2ff", // Carbon blue 20
    "bg-tab": "#e0e0e0",
    "btn-primary": "#0f62fe", // Carbon blue 60
    "btn-primary-hover": "#0050e6",
    "btn-secondary": "#e0e0e0",
    "btn-secondary-hover": "#c6c6c6",
    "btn-text": "#ffffff",
    focus: "#0f62fe",
    link: "#0f62fe",
    "link-strong": "#0043ce", // Carbon blue 70
    text: "#161616", // Carbon gray 100
    "text-strong": "#000000",
    "text-muted": "#525252", // Carbon gray 70
    border: "#e0e0e0", // Carbon gray 20
    "border-strong": "#8d8d8d", // Carbon gray 50: 3:1 against white
    "status-bar": "#0043ce", // Carbon blue 70
    "status-bar-text": "#ffffff",
    "status-bar-hover": "#ffffff1f",
    "status-good": "#42be65", // Carbon green 40, readable on the blue bar
    "status-warn": "#f1c21b", // Carbon yellow 30
    "status-bad": "#ff8389", // Carbon red 40
    accent: "#8a3ffc", // Carbon purple 60
    "accent-from": "#0f62fe",
    "accent-to": "#a56eff", // Bob Shell banner gradient
    info: "#0043ce",
    // Carbon 70 grades: text in these colors stays above 4.5:1 on tints and gray layers.
    error: "#a2191f", // Carbon red 70
    warning: "#684e00", // Carbon yellow 70
    success: "#0e6027", // Carbon green 70
    "success-soft": "#0e6027",
    "deleted-soft": "#a2191f",
    "modified-soft": "#684e00",
    "diff-add-bg": "#a7f0ba80", // Carbon green 20
    "diff-del-bg": "#ffd7d980", // Carbon red 20
    "user-bubble": "#d0e2ff", // Carbon blue 20
    badge: "#e0e0e0",
    shadow: "#00000029",
    overlay: "#16161680", // Carbon overlay
    logo: "#161616", // the white Bob logo, drawn in the text color
  },
};

export const themes: Theme[] = [bobDark, bobLight];
export const DEFAULT_THEME = bobDark.id;
const STORAGE_KEY = "bobos.console.theme";

export function findTheme(id: string | null | undefined): Theme {
  return themes.find((t) => t.id === id) ?? bobDark;
}

export function savedTheme(): Theme {
  try {
    return findTheme(localStorage.getItem(STORAGE_KEY));
  } catch {
    return bobDark;
  }
}

/** Set the theme's tokens as CSS custom properties on the document, and remember the choice. */
export function applyTheme(theme: Theme, remember = true): void {
  const root = document.documentElement;
  for (const [name, value] of Object.entries(theme.tokens)) root.style.setProperty(`--${name}`, value);
  root.style.setProperty("color-scheme", theme.scheme);
  root.dataset.theme = theme.id;
  if (remember) {
    try {
      localStorage.setItem(STORAGE_KEY, theme.id);
    } catch {
      // storage can be blocked; the theme still applies for this page
    }
  }
}
