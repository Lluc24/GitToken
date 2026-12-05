import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { type GithubLogin, githubLogin } from "./login";
import {
  type ConnectedKey,
  leaderboardApiPath,
  profileSearchEventPath,
  sessionPath,
  signOutPath,
  userPath,
  withConnectedKey,
} from "./paths";

const rarity = z.enum(["common", "rare", "epic", "legendary", "champion"]);

export type Rarity = z.infer<typeof rarity>;

/** Post: the JSON body parsed by schema, or an Error naming source when it is unreadable or unexpected. */
async function parseBody<T>(
  response: Response,
  schema: z.ZodType<T>,
  source: string,
): Promise<T> {
  let rawBody: unknown;
  try {
    rawBody = await response.json();
  } catch {
    throw new Error(`${source} returned an unreadable response`);
  }
  const parsed = schema.safeParse(rawBody);
  if (!parsed.success) {
    throw new Error(`${source} returned an unexpected response`);
  }
  return parsed.data;
}

const rankedProfile = z
  .object({ login: githubLogin, total_tokens: z.number(), rarity })
  .transform((body) => ({
    login: body.login,
    totalTokens: body.total_tokens,
    rarity: body.rarity,
  }));

type RankedProfile = z.output<typeof rankedProfile>;

async function fetchProfileTokens(
  login: GithubLogin,
  connectedKey: ConnectedKey | null,
): Promise<RankedProfile> {
  const response = await fetch(withConnectedKey(userPath(login), connectedKey));
  if (response.status === 404) {
    throw new Error(`No GitHub user named ${login}`);
  }
  if (!response.ok) {
    throw new Error(`The GitToken API answered ${response.status}`);
  }
  return parseBody(response, rankedProfile, "The GitToken API");
}

export function useProfileTokens(
  login: GithubLogin,
  connectedKey: ConnectedKey | null,
) {
  return useQuery({
    queryKey: ["profile-tokens", login, connectedKey],
    queryFn: () => fetchProfileTokens(login, connectedKey),
    retry: false,
  });
}

const session = z
  .object({
    login: githubLogin,
    is_app_installed: z.boolean(),
    install_url: z.url({ protocol: /^https$/, hostname: /^github\.com$/ }),
  })
  .transform((body) => ({
    login: body.login,
    isAppInstalled: body.is_app_installed,
    installUrl: body.install_url,
  }));

export type Session = z.output<typeof session>;

async function fetchSession(): Promise<Session | null> {
  const response = await fetch(sessionPath);
  if (!response.ok) {
    throw new Error(`The GitToken API answered ${response.status}`);
  }
  return parseBody(response, session.nullable(), "The GitToken API");
}

const sessionQueryKey = ["session"] as const;
// Each session read costs the backend a GitHub call.
const sessionStaleTimeMilliseconds = 5 * 60 * 1000;

export function useSession() {
  return useQuery({
    queryKey: sessionQueryKey,
    queryFn: fetchSession,
    retry: false,
    staleTime: sessionStaleTimeMilliseconds,
    refetchOnWindowFocus: false,
  });
}

async function signOut(): Promise<void> {
  const response = await fetch(signOutPath, { method: "POST" });
  if (!response.ok) {
    throw new Error(`The GitToken API answered ${response.status}`);
  }
}

export function useSignOut() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: signOut,
    onSuccess: () => queryClient.setQueryData(sessionQueryKey, null),
  });
}

async function fetchLeaderboard(): Promise<RankedProfile[]> {
  const response = await fetch(leaderboardApiPath);
  if (!response.ok) {
    throw new Error("The leaderboard is unavailable right now.");
  }
  return parseBody(response, z.array(rankedProfile), "The leaderboard");
}

export function useLeaderboard() {
  return useQuery({
    queryKey: ["leaderboard"],
    queryFn: fetchLeaderboard,
    retry: false,
  });
}

/** Post: the search is queued for the backend; navigation never waits on it and a lost beacon is ignored. */
export function sendProfileSearchBeacon(login: GithubLogin): void {
  navigator.sendBeacon(
    profileSearchEventPath,
    new Blob([JSON.stringify({ login })], { type: "application/json" }),
  );
}
