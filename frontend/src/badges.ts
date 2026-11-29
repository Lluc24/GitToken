import type { GithubLogin } from "./login";
import {
  activityCardPath,
  badgeCardPath,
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

export type WidgetBadge = {
  readonly id: string;
  readonly name: string;
  readonly widget: Widget;
};

export type Badge = WidgetBadge & {
  readonly path: (login: GithubLogin, theme: Theme) => string;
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
];

// GitHub already draws this graph on every profile, so it is offered on the home screen only.
export const widgetOnlyBadges: readonly WidgetBadge[] = [
  {
    id: "all-commits",
    name: "All commits",
    widget: commitsWidget,
  },
];
