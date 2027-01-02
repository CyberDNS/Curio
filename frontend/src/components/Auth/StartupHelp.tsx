import React from "react";

/** Why Curio cannot open yet; shown only before the server first answered */
export type StartupProblem =
  | { kind: "notRunning" }
  | {
      kind: "notSetUp";
      /** No way to sign in chosen, or a login provider only partly set */
      problem: "no_sign_in" | "incomplete_provider";
      /** Names of the missing provider settings, never their values */
      missing: string[];
    };

export const PROVIDER_SETTINGS = [
  "OAUTH_CLIENT_ID",
  "OAUTH_CLIENT_SECRET",
  "OAUTH_SERVER_METADATA_URL",
  "OAUTH_REDIRECT_URI",
];

const README = "https://github.com/CyberDNS/Curio#-sign-in-provider";
const README_SINGLE_USER = "https://github.com/CyberDNS/Curio#single-user-mode";

const Code: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <code className="font-mono text-[0.85em] bg-newspaper-100 px-1 py-0.5 break-all">
    {children}
  </code>
);

const Frame: React.FC<{ title: string; children: React.ReactNode }> = ({
  title,
  children,
}) => (
  <main className="min-h-screen bg-newspaper-50 px-4 py-10 sm:py-16">
    <div className="max-w-xl mx-auto">
      <p className="font-serif text-3xl font-bold text-center text-newspaper-900">
        Curio
      </p>
      <div className="border-t border-b border-newspaper-900 mt-3 mb-8">
        <div className="border-t border-newspaper-900 my-0.5" />
      </div>
      <h1 className="text-xl font-semibold text-newspaper-900 mb-3">{title}</h1>
      <div className="text-newspaper-700 space-y-4 leading-relaxed">{children}</div>
      <p className="mt-10 text-sm text-newspaper-500">
        This page goes on by itself as soon as Curio answers.
      </p>
    </div>
  </main>
);

const NotSetUp: React.FC<{ missing: string[]; incomplete: boolean }> = ({
  missing,
  incomplete,
}) => (
  <Frame
    title={
      incomplete
        ? "The login provider settings are incomplete"
        : "Choose how readers sign in"
    }
  >
    {incomplete ? (
      <p>
        Some login provider settings are filled in, others are missing:{" "}
        {missing.map((name, i) => (
          <React.Fragment key={name}>
            {i > 0 && ", "}
            <Code>{name}</Code>
          </React.Fragment>
        ))}
        . Curio does not start until one of the two ways below is complete.
      </p>
    ) : (
      <p>
        Curio does not start until you choose one of two ways. Set it in the
        container&apos;s settings, then restart the container.
      </p>
    )}

    <section aria-labelledby="way-single" className="border-l-2 border-newspaper-900 pl-4">
      <h2 id="way-single" className="font-semibold text-newspaper-900">
        One reader, without sign-in
      </h2>
      <p className="mt-1">
        Set <Code>SINGLE_USER_MODE=true</Code> and leave the four login provider
        settings empty. Then everybody who can reach Curio can read and change
        everything and cause AI costs: only for a home network or behind a proxy
        with its own sign-in, never directly on the internet.{" "}
        <a href={README_SINGLE_USER} className="underline hover:text-newspaper-900">
          More about single-user mode
        </a>
      </p>
    </section>

    <section aria-labelledby="way-provider" className="border-l-2 border-newspaper-900 pl-4">
      <h2 id="way-provider" className="font-semibold text-newspaper-900">
        Several readers, with a login provider
      </h2>
      <p className="mt-1">An OpenID Connect login provider, with these four settings:</p>
      <ul className="mt-2 space-y-1">
        {PROVIDER_SETTINGS.map((name) => (
          <li key={name}>
            <Code>{name}</Code>
            {missing.includes(name) && (
              <span className="ml-2 text-sm font-semibold text-red-800">missing</span>
            )}
          </li>
        ))}
      </ul>
      <p className="mt-2">
        <a href={README} className="underline hover:text-newspaper-900">
          How to set up a login provider
        </a>
      </p>
    </section>

    {incomplete && <p>Then restart the container.</p>}
  </Frame>
);

const StartupHelp: React.FC<{ problem: StartupProblem }> = ({ problem }) => {
  if (problem.kind === "notSetUp") {
    return (
      <NotSetUp
        missing={problem.missing}
        incomplete={problem.problem === "incomplete_provider"}
      />
    );
  }
  return (
    <Frame title="Curio is not running yet">
      <p>
        The web page is there, but Curio itself does not answer. It may still be
        starting, or something keeps it from starting: the container log names
        the reason.
      </p>
    </Frame>
  );
};

export default StartupHelp;
