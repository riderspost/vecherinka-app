import { mountHubShell } from "./shell.js";
import { renderGamesTab } from "./gamesTab.js";
import { renderIdeasTab } from "./ideasTab.js";
import { renderSettingsTab } from "../profileSettings.js";
import { renderFriendsTab } from "../friends/friendsTab.js";
import { renderOnlineTab } from "./onlineTab.js";
import { renderPrivacyTab } from "../privacyTab.js";

const RENDERERS = {
  games: renderGamesTab,
  online: renderOnlineTab,
  friends: renderFriendsTab,
  ideas: renderIdeasTab,
  settings: renderSettingsTab,
  privacy: renderPrivacyTab,
};

// The tabs of the home screen: games, own ideas, settings.
export function renderHub(container, tab) {
  const shell = mountHubShell(container, tab);
  RENDERERS[tab](shell);
}
