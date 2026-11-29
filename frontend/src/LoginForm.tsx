import { type FormEvent, useId, useState } from "react";
import { sendProfileSearchBeacon } from "./api";
import { glassClassName, raisedPrimaryActionClassName } from "./glass";
import { type GithubLogin, parseGithubLogin } from "./login";

type LoginFormProps = {
  initialLogin: string;
  submitLabel: string;
  onSubmitLogin: (login: GithubLogin) => void;
};

export function LoginForm({
  initialLogin,
  submitLabel,
  onSubmitLogin,
}: LoginFormProps) {
  const [typedLogin, setTypedLogin] = useState(initialLogin);
  const [isInvalid, setIsInvalid] = useState(false);
  const errorId = useId();

  function submitLogin(event: FormEvent) {
    event.preventDefault();
    const login = parseGithubLogin(typedLogin.trim());
    setIsInvalid(login === null);
    if (login !== null) {
      onSubmitLogin(login);
      sendProfileSearchBeacon(login);
    }
  }

  return (
    <div className="flex w-full flex-col gap-2">
      <form
        onSubmit={submitLogin}
        className={`flex w-full items-center gap-2 rounded-full p-1.5 pl-5 focus-within:ring-2 focus-within:ring-night/40 dark:focus-within:ring-white/40 ${glassClassName}`}
      >
        <label className="flex min-w-0 flex-1 flex-col">
          <span className="sr-only">GitHub username</span>
          <input
            value={typedLogin}
            onChange={(event) => {
              setTypedLogin(event.target.value);
              setIsInvalid(false);
            }}
            aria-invalid={isInvalid}
            aria-describedby={isInvalid ? errorId : undefined}
            placeholder="GitHub user"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            enterKeyHint="search"
            className="w-full bg-transparent py-2 text-base text-night sm:text-lg dark:text-white outline-none placeholder:text-night/40 dark:placeholder:text-white/40"
          />
        </label>
        <button
          type="submit"
          className={`shrink-0 whitespace-nowrap px-5 py-3 sm:px-6 ${raisedPrimaryActionClassName}`}
        >
          {submitLabel}
        </button>
      </form>
      {isInvalid && (
        <p
          id={errorId}
          role="alert"
          className="px-5 text-rose-700 text-sm dark:text-rose-200"
        >
          Enter a GitHub username: letters, numbers and hyphens, up to 39
          characters.
        </p>
      )}
    </div>
  );
}
