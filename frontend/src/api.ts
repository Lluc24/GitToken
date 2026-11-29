import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { type GithubLogin, githubLogin } from "./login";
import {
  type ConnectedKey,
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

const profileTokensResponse = z.object({
  login: githubLogin,
  total_tokens: z.number(),
  rarity,
  includes_private_repositories: z.boolean(),
});

export type ProfileTokens = {
  login: GithubLogin;
  totalTokens: number;
  rarity: Rarity;
  includesPrivateRepositories: boolean;
};

async function fetchProfileTokens(
  login: GithubLogin,
  connectedKey: ConnectedKey | null,
): Promise<ProfileTokens> {
  const response = await fetch(withConnectedKey(userPath(login), connectedKey));
  if (response.status === 404) {
    throw new Error(`No GitHub user named ${login}`);
  }
  if (!response.ok) {
    throw new Error(`The GitToken API answered ${response.status}`);
  }
  const body = await parseBody(
    response,
    profileTokensResponse,
    "The GitToken API",
  );
  return {
    login: body.login,
    totalTokens: body.total_tokens,
    rarity: body.rarity,
    includesPrivateRepositories: body.includes_private_repositories,
  };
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

const sessionResponse = z
  .object({
    login: githubLogin,
    is_app_installed: z.boolean(),
    install_url: z.url({ protocol: /^https$/, hostname: /^github\.com$/ }),
  })
  .nullable();

export type Session = {
  login: GithubLogin;
  isAppInstalled: boolean;
  installUrl: string;
};

async function fetchSession(): Promise<Session | null> {
  const response = await fetch(sessionPath);
  if (!response.ok) {
    throw new Error(`The GitToken API answered ${response.status}`);
  }
  const body = await parseBody(response, sessionResponse, "The GitToken API");
  return body === null
    ? null
    : {
        login: body.login,
        isAppInstalled: body.is_app_installed,
        installUrl: body.install_url,
      };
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

const leaderboardResponse = z.array(
  z.object({
    login: githubLogin,
    total_tokens: z.number(),
    rarity,
  }),
);

export type LeaderboardEntry = {
  login: GithubLogin;
  totalTokens: number;
  rarity: Rarity;
};

async function fetchLeaderboard(): Promise<LeaderboardEntry[]> {
  const response = await fetch("/v1/leaderboard");
  if (!response.ok)
    throw new Error("The leaderboard is unavailable right now.");
  const body = await parseBody(
    response,
    leaderboardResponse,
    "The leaderboard",
  );
  return body.map((entry) => ({
    login: entry.login,
    totalTokens: entry.total_tokens,
    rarity: entry.rarity,
  }));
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
    "/v1/events/profile-search",
    new Blob([JSON.stringify({ login })], { type: "application/json" }),
  );
}
