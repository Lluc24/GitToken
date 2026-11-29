import { useEffect, useState } from "react";
import {
  BrowserRouter,
  Link,
  Route,
  Routes,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { useProfileTokens } from "./api";
import { BadgesPage } from "./BadgesPage";
import { ConnectGithub } from "./ConnectGithub";
import { ErrorNotice } from "./ErrorNotice";
import { formatTokens } from "./format";
import { glassClassName, navLinkClassName } from "./glass";
import { Leaderboard } from "./Leaderboard";
import { LoginForm } from "./LoginForm";
import {
  type GithubLogin,
  invalidLoginMessage,
  parseRouteLogin,
} from "./login";
import {
  badgesIndexPath,
  badgesPagePath,
  type ConnectedKey,
  homePath,
  leaderboardPath,
  parseConnectedKey,
  profileCardPath,
  profilePath,
  withConnectedKey,
} from "./paths";
import { ShareCard } from "./ShareCard";
import { ThemeToggle } from "./ThemeToggle";
import { useTheme } from "./theme";

function ProfileTokensResult({
  login,
  connectedKey,
}: {
  login: GithubLogin;
  connectedKey: ConnectedKey | null;
}) {
  const profileTokens = useProfileTokens(login, connectedKey);
  const theme = useTheme();

  if (profileTokens.isPending) {
    return (
      <p
        className={`animate-pulse rounded-full px-5 py-2 text-night/60 dark:text-white/60 ${glassClassName}`}
      >
        Reading {login}'s commits…
      </p>
    );
  }
  if (profileTokens.isError) {
    return <ErrorNotice message={profileTokens.error.message} />;
  }
  const { data } = profileTokens;
  return (
    <section className="flex flex-col items-center gap-6">
      <img
        src={withConnectedKey(profileCardPath(data.login, theme), connectedKey)}
        alt={`${data.login}: ${formatTokens(data.totalTokens)} estimated tokens, ${data.rarity}`}
        width={300}
        className="drop-shadow-[0_24px_40px_rgb(15_23_42/0.18)] dark:drop-shadow-[0_30px_50px_rgb(0_0_0/0.6)]"
      />
      <ShareCard
        login={data.login}
        totalTokens={data.totalTokens}
        connectedKey={connectedKey}
      />
    </section>
  );
}

function ProfilePage({
  onViewLogin,
}: {
  onViewLogin: (login: GithubLogin | null) => void;
}) {
  const { login: routeLogin } = useParams();
  const login = parseRouteLogin(routeLogin);
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  useEffect(() => onViewLogin(login), [onViewLogin, login]);

  return (
    <main className="mx-auto flex max-w-xl flex-col items-center gap-8 px-4 py-12">
      <h1 className="bg-gradient-to-br from-night dark:from-white via-night dark:via-white to-night/40 dark:to-white/40 bg-clip-text font-extrabold text-6xl text-transparent tracking-tighter sm:text-7xl">
        GitToken
      </h1>
      <LoginForm
        key={routeLogin}
        initialLogin={routeLogin ?? ""}
        submitLabel="Scan"
        onSubmitLogin={(typedLogin) => navigate(profilePath(typedLogin))}
      />
      {routeLogin !== undefined &&
        (login === null ? (
          <ErrorNotice message={invalidLoginMessage(routeLogin)} />
        ) : (
          <ProfileTokensResult
            login={login}
            connectedKey={parseConnectedKey(searchParams)}
          />
        ))}
    </main>
  );
}

const blobClassName =
  "absolute inset-0 opacity-55 from-[calc(var(--blob-radius)-180px)] via-[length:var(--blob-radius)] to-transparent to-[calc(var(--blob-radius)+180px)]";

export function App() {
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [lastLogin, setLastLogin] = useState<GithubLogin | null>(null);

  return (
    <BrowserRouter>
      <div className="relative min-h-screen overflow-clip">
        <div aria-hidden="true" className="fixed inset-0 -z-10">
          <div
            className={`${blobClassName} [--blob-radius:27.5vmax] bg-radial-[circle_at_calc(var(--blob-radius)-10%)_calc(var(--blob-radius)-10%)] from-cyan-300 via-cyan-300/50 dark:from-cyan-500 dark:via-cyan-500/50`}
          />
          <div
            className={`${blobClassName} [--blob-radius:25vmax] bg-radial-[circle_at_calc(115%-var(--blob-radius))_calc(20%+var(--blob-radius))] from-violet-300 via-violet-300/50 dark:from-violet-600 dark:via-violet-600/50`}
          />
          <div
            className={`${blobClassName} [--blob-radius:22.5vmax] bg-radial-[circle_at_calc(20%+var(--blob-radius))_calc(120%-var(--blob-radius))] from-pink-300 via-pink-300/50 dark:from-fuchsia-500 dark:via-fuchsia-500/50`}
          />
        </div>
        <header
          className={`sticky top-4 z-10 mx-auto mt-4 flex w-[calc(100%-2rem)] max-w-[calc(var(--container-3xl)-2rem)] flex-wrap items-center justify-between gap-x-1 py-2 pr-2 pl-4 ${isMenuOpen ? "rounded-[28px] sm:rounded-full" : "rounded-full"}`}
        >
          {/* On its own layer: a backdrop filter on the header itself would stop the account menu from blurring the page. */}
          <div
            aria-hidden="true"
            className={`absolute inset-0 -z-10 rounded-[inherit] backdrop-blur-xl ${glassClassName}`}
          />
          <Link
            to={lastLogin === null ? homePath : profilePath(lastLogin)}
            className="flex items-center gap-2.5 font-bold text-lg tracking-tight"
            onClick={() => setIsMenuOpen(false)}
          >
            <svg viewBox="0 0 32 32" className="size-8" aria-hidden="true">
              <defs>
                <linearGradient id="logo-fill" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0" stopColor="#67e8f9" />
                  <stop offset="0.5" stopColor="#a78bfa" />
                  <stop offset="1" stopColor="#f0abfc" />
                </linearGradient>
                <linearGradient id="logo-sheen" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor="#fff" stopOpacity="0.7" />
                  <stop offset="0.5" stopColor="#fff" stopOpacity="0" />
                </linearGradient>
              </defs>
              <path d="M16 2 29 9v14l-13 7L3 23V9Z" fill="url(#logo-fill)" />
              <path d="M16 2 29 9v14l-13 7L3 23V9Z" fill="url(#logo-sheen)" />
              <path
                d="m12 10-5 6 5 6m8-12 5 6-5 6"
                fill="none"
                stroke="#05060f"
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth="2.5"
              />
            </svg>
            <span className="max-[419px]:sr-only">GitToken</span>
          </Link>
          <nav
            id="site-menu"
            className={`flex items-center gap-1 text-sm max-sm:order-last max-sm:w-full max-sm:flex-col max-sm:items-stretch max-sm:pt-2 max-sm:pb-1 max-sm:text-base max-sm:*:py-3 sm:ml-auto ${isMenuOpen ? "" : "max-sm:hidden"}`}
          >
            <Link
              to={leaderboardPath}
              className={navLinkClassName}
              onClick={() => setIsMenuOpen(false)}
            >
              Leaderboard
            </Link>
            <Link
              to={
                lastLogin === null ? badgesIndexPath : badgesPagePath(lastLogin)
              }
              className={navLinkClassName}
              onClick={() => setIsMenuOpen(false)}
            >
              Badges
            </Link>
          </nav>
          <div className="flex items-center gap-1">
            <ConnectGithub />
            <ThemeToggle />
            <button
              type="button"
              aria-expanded={isMenuOpen}
              aria-controls="site-menu"
              aria-label="Menu"
              onClick={() => setIsMenuOpen(!isMenuOpen)}
              className="flex size-10 items-center justify-center rounded-full text-night/80 hover:bg-night/15 hover:text-night sm:hidden dark:text-white/80 dark:hover:bg-white/15 dark:hover:text-white"
            >
              <svg
                viewBox="0 0 24 24"
                className="size-5"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <path
                  d={
                    isMenuOpen
                      ? "M6 6l12 12M18 6 6 18"
                      : "M4 7h16M4 12h16M4 17h16"
                  }
                />
              </svg>
            </button>
          </div>
        </header>
        <Routes>
          <Route
            path={homePath}
            element={<ProfilePage onViewLogin={setLastLogin} />}
          />
          <Route
            path="/:login"
            element={<ProfilePage onViewLogin={setLastLogin} />}
          />
          <Route
            path={badgesIndexPath}
            element={<BadgesPage onViewLogin={setLastLogin} />}
          />
          <Route
            path="/:login/badges"
            element={<BadgesPage onViewLogin={setLastLogin} />}
          />
          <Route
            path={leaderboardPath}
            element={
              <main className="mx-auto max-w-xl px-4 py-12">
                <Leaderboard />
              </main>
            }
          />
          <Route
            path="*"
            element={
              <main className="mx-auto max-w-xl px-4 py-12">
                <h1 className="font-bold text-3xl tracking-tight">
                  Page not found
                </h1>
                <Link
                  to={homePath}
                  className="text-cyan-700 hover:text-cyan-600 dark:text-cyan-300 dark:hover:text-cyan-200"
                >
                  Back to GitToken
                </Link>
              </main>
            }
          />
        </Routes>
      </div>
    </BrowserRouter>
  );
}
