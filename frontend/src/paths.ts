import { z } from "zod";
import type { GithubLogin } from "./login";
import type { Theme } from "./theme";

export const homePath = "/";
export const badgesIndexPath = "/badges";
export const leaderboardPath = "/leaderboard";

export function profilePath(login: GithubLogin): string {
  return `/${login}`;
}

export function badgesPagePath(login: GithubLogin): string {
  return `${profilePath(login)}/badges`;
}

export const agentsPath = "/v1/agents";
export const sessionPath = "/v1/session";
export const signInPath = `${sessionPath}/sign-in`;
export const signOutPath = `${sessionPath}/sign-out`;
export const leaderboardApiPath = "/v1/leaderboard";
export const profileSearchEventPath = "/v1/events/profile-search";

export function userPath(login: GithubLogin): string {
  return `/v1/users/${login}`;
}

export function activityPath(login: GithubLogin): string {
  return `${userPath(login)}/activity`;
}

export function commitsPath(login: GithubLogin): string {
  return `${userPath(login)}/commits`;
}

export const listAvatarSizePixels = 64;

export function avatarUrl(login: GithubLogin, sizePixels: number): string {
  return `https://avatars.githubusercontent.com/${login}?size=${sizePixels}`;
}

export function profileCardPath(login: GithubLogin, theme: Theme): string {
  return `/v1/badges/${login}/profile.svg?theme=${theme}`;
}

export function wideProfileCardPath(login: GithubLogin, theme: Theme): string {
  return `/v1/badges/${login}/wide-profile.svg?theme=${theme}`;
}

export function badgeCardPath(login: GithubLogin, theme: Theme): string {
  return `/v1/badges/${login}.svg?theme=${theme}`;
}

export function activityCardPath(login: GithubLogin, theme: Theme): string {
  return `/v1/badges/${login}/activity.svg?theme=${theme}`;
}

export function commitsCardPath(login: GithubLogin, theme: Theme): string {
  return `/v1/badges/${login}/commits.svg?theme=${theme}`;
}

// The uuid4().hex[:8] key the GitHub App setup redirect in backend/src/gittoken/api.py adds, so the CDN's
// copy from before the install is skipped.
const connectedKey = z
  .string()
  .regex(/^[0-9a-f]{8}$/)
  .brand<"ConnectedKey">();

export type ConnectedKey = z.infer<typeof connectedKey>;

/** Post: null when the URL has no connected key or it is malformed. */
export function parseConnectedKey(
  searchParams: URLSearchParams,
): ConnectedKey | null {
  const parsed = connectedKey.safeParse(searchParams.get("connected"));
  return parsed.success ? parsed.data : null;
}

export function withConnectedKey(
  path: string,
  key: ConnectedKey | null,
): string {
  const separator = path.includes("?") ? "&" : "?";
  return key === null ? path : `${path}${separator}connected=${key}`;
}
