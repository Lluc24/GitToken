import type { GithubLogin } from "./login";
import {
  activityCardPath,
  badgeCardPath,
  commitsCardPath,
  profileCardPath,
  wideProfileCardPath,
} from "./paths";
import type { Theme } from "./theme";
import {
  activityWidget,
  cardWidget,
  commitsWidget,
  profileWidget,
  type Widget,
  wideProfileWidget,
} from "./widget";

export type Badge = {
  readonly id: string;
  readonly name: string;
  readonly path: (login: GithubLogin, theme: Theme) => string;
  readonly widget: Widget;
};

export const badges: readonly Badge[] = [
  {
    id: "profile",
    name: "Profile",
    path: profileCardPath,
    widget: profileWidget,
  },
  {
    id: "wide-profile",
    name: "Wide profile",
    path: wideProfileCardPath,
    widget: wideProfileWidget,
  },
  {
    id: "card",
    name: "Card",
    path: badgeCardPath,
    widget: cardWidget,
  },
  {
    id: "agent-activity",
    name: "Agent activity",
    path: activityCardPath,
    widget: activityWidget,
  },
  {
    id: "all-commits",
    name: "All commits",
    path: commitsCardPath,
    widget: commitsWidget,
  },
];
