import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { formatTokens } from "./format";
import {
  glassClassName,
  pressableClassName,
  raisedPrimaryActionClassName,
} from "./glass";
import type { GithubLogin } from "./login";
import {
  badgesPagePath,
  type ConnectedKey,
  profileCardPath,
  profilePath,
  withConnectedKey,
} from "./paths";
import { type Theme, useTheme } from "./theme";

type ShareCardProps = {
  login: GithubLogin;
  totalTokens: number;
  connectedKey: ConnectedKey | null;
};

async function renderCardPng(
  login: GithubLogin,
  theme: Theme,
  connectedKey: ConnectedKey | null,
): Promise<File> {
  const card = new Image();
  card.src = withConnectedKey(profileCardPath(login, theme), connectedKey);
  await card.decode();
  const canvas = document.createElement("canvas");
  canvas.width = card.naturalWidth * 2;
  canvas.height = card.naturalHeight * 2;
  canvas.getContext("2d")?.drawImage(card, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise<Blob | null>((resolve) =>
    canvas.toBlob(resolve, "image/png"),
  );
  if (blob === null) {
    throw new Error("The card could not be turned into an image");
  }
  return new File([blob], `${login}-gittoken.png`, { type: "image/png" });
}

export function ShareCard({
  login,
  totalTokens,
  connectedKey,
}: ShareCardProps) {
  const [status, setStatus] = useState("");
  const theme = useTheme();
  const [cardFile, setCardFile] = useState<File | null>(null);
  const profileUrl = `${window.location.origin}${profilePath(login)}`;
  const postText = `${login} spent an estimated ${formatTokens(totalTokens)} tokens through coding agents. What's your GitToken card?`;

  // Safari only opens the share sheet right after a click, so the image is ready before it.
  useEffect(() => {
    let isCurrent = true;
    setCardFile(null);
    renderCardPng(login, theme, connectedKey)
      .then((file) => {
        if (isCurrent) {
          setCardFile(file);
        }
      })
      .catch(() => {
        if (isCurrent) {
          setCardFile(null);
        }
      });
    return () => {
      isCurrent = false;
    };
  }, [login, theme, connectedKey]);

  async function share() {
    if (typeof navigator.share === "function") {
      const shareData: ShareData = {
        title: "GitToken",
        text: postText,
        url: profileUrl,
      };
      try {
        await navigator.share(
          cardFile !== null && navigator.canShare({ files: [cardFile] })
            ? { ...shareData, files: [cardFile] }
            : shareData,
        );
      } catch (error) {
        // The user closing the share sheet is not a failure.
        if (!(error instanceof DOMException && error.name === "AbortError")) {
          setStatus("Sharing did not work this time");
        }
      }
    } else {
      try {
        await navigator.clipboard.writeText(profileUrl);
        setStatus("Link copied");
      } catch {
        setStatus(`Copy this link: ${profileUrl}`);
      }
    }
  }

  return (
    <section
      aria-label="Share this card"
      className="flex flex-col items-center gap-3"
    >
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={share}
          aria-label="Share"
          title="Share"
          className={`flex size-11 items-center justify-center ${raisedPrimaryActionClassName}`}
        >
          <svg
            viewBox="0 0 24 24"
            className="size-5"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M12 15V3m0 0L8 7m4-4 4 4" />
            <path d="M8 10H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8a2 2 0 0 0-2-2h-2" />
          </svg>
        </button>
        <Link
          to={badgesPagePath(login)}
          aria-label="Add this card to your README"
          className={`flex h-11 items-center gap-1.5 rounded-full px-4 font-semibold text-night text-sm dark:text-white ${glassClassName} ${pressableClassName}`}
        >
          <svg
            viewBox="0 0 24 24"
            className="size-4"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M12 5v14M5 12h14" />
          </svg>
          README
        </Link>
      </div>
      <p
        role="status"
        className="min-h-5 text-night/60 dark:text-white/60 text-sm"
      >
        {status}
      </p>
    </section>
  );
}
