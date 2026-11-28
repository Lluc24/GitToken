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
  readonly description: string;
  readonly widget: Widget;
};

export type Badge = WidgetBadge & {
  readonly path: (login: GithubLogin, theme: Theme) => string;
};

export const badges: readonly Badge[] = [
  {
    id: "profile",
    name: "Profile",
    description: "Your photo, rarity, total tokens and top agents.",
    path: profileCardPath,
    widget: profileWidget,
  },
  {
    id: "wide-profile",
    name: "Wide profile",
    description: "Your photo beside your rarity, total tokens and top agents.",
    path: wideProfileCardPath,
    widget: wideProfileWidget,
  },
  {
    id: "card",
    name: "Card",
    description: "Rarity, total tokens and top agents, without the photo.",
    path: badgeCardPath,
    widget: cardWidget,
  },
  {
    id: "agent-activity",
    name: "Agent activity",
    description: "A year of agent commits by day, shaded by tokens.",
    path: activityCardPath,
    widget: activityWidget,
  },
];

// GitHub already draws this graph on every profile, so it is offered on the home screen only.
export const widgetOnlyBadges: readonly WidgetBadge[] = [
  {
    id: "all-commits",
    name: "All commits",
    description:
      "Your commits by day, agent or not, as GitHub counts them for your public profile.",
    widget: commitsWidget,
  },
];
