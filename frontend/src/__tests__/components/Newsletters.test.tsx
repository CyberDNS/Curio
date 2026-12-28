import { describe, it, expect, beforeEach, vi } from "vitest";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import FeedSettings from "../../components/Settings/FeedSettings";
import ReadingDialog from "../../components/Articles/ReadingDialog";
import { ServiceNotices } from "../../components/Articles/StatusNotices";
import { useArticleActions } from "../../hooks/useArticleActions";
import * as api from "../../services/api";
import { mockApiDefaults, quietStatus } from "../../test/apiMock";
import type { AppStatus, Newsletter, WaitingEmail } from "../../types";
import {
  closeReading,
  openReading,
  readingDocument,
} from "../../utils/readingView";

vi.mock("../../services/api");

const proxied = (url: string) => `/api/proxy/image?url=${encodeURIComponent(url)}`;

const waiting: WaitingEmail = {
  id: 7,
  sender: "hello@tidepool.example",
  sender_name: "Tidepool Notes",
  subject: "Please confirm your subscription",
  sent_at: "2026-12-28T08:00:00",
  received_at: "2026-12-28T08:01:00",
};

const newsletter: Newsletter = {
  id: 3,
  name: "Morning Kettle",
  sender: "digest@kettle.example",
  mode: "auto",
  is_active: true,
  unsubscribe_url: "https://kettle.example/unsubscribe?s=1",
  last_issue_at: "2026-12-28T06:00:00",
};

function wrapper(children: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      {children}
      <ReadingDialog />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockApiDefaults();
  vi.mocked(api.getProxiedImageUrl).mockImplementation((url) =>
    url ? proxied(url) : null
  );
  vi.mocked(api.getFeeds).mockResolvedValue([]);
  vi.mocked(api.getNewsletterAddress).mockResolvedValue(
    "curio+abcdefghijklmnopqrstuvwx@mail.example"
  );
  vi.mocked(api.getWaitingEmails).mockResolvedValue([waiting]);
  vi.mocked(api.getNewsletters).mockResolvedValue([newsletter]);
  act(() => closeReading());
});

describe("Newsletters in the Feeds tab", () => {
  it("is hidden when the server has no newsletter mailbox", async () => {
    wrapper(<FeedSettings />);
    await screen.findByText(/No feeds added yet/);
    expect(screen.queryByText("Newsletters")).not.toBeInTheDocument();
    expect(api.getNewsletterAddress).not.toHaveBeenCalled();
  });

  it("shows the personal address, waiting emails and newsletters", async () => {
    vi.mocked(api.getStatus).mockResolvedValue({
      ...quietStatus,
      newsletters: true,
    });
    wrapper(<FeedSettings />);

    expect(
      await screen.findByText("curio+abcdefghijklmnopqrstuvwx@mail.example")
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Please confirm your subscription")
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Tidepool Notes <hello@tidepool.example>/)
    ).toBeInTheDocument();
    expect(await screen.findByText("Morning Kettle")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /open the sender's unsubscribe page/ })
    ).toHaveAttribute("href", "https://kettle.example/unsubscribe?s=1");
  });

  it("approves a sender and discards an email", async () => {
    vi.mocked(api.getStatus).mockResolvedValue({
      ...quietStatus,
      newsletters: true,
    });
    vi.mocked(api.approveWaitingEmail).mockResolvedValue({
      newsletter,
      new_articles: 1,
    });
    vi.mocked(api.discardWaitingEmail).mockResolvedValue();
    const user = userEvent.setup();
    wrapper(<FeedSettings />);

    await user.click(await screen.findByRole("button", { name: /Approve sender/ }));
    expect(vi.mocked(api.approveWaitingEmail).mock.calls[0][0]).toBe(7);
    await user.click(screen.getByRole("button", { name: /Discard/ }));
    expect(vi.mocked(api.discardWaitingEmail).mock.calls[0][0]).toBe(7);
  });

  it("changes the mode, stops a newsletter and renews the address", async () => {
    vi.mocked(api.getStatus).mockResolvedValue({
      ...quietStatus,
      newsletters: true,
    });
    vi.mocked(api.updateNewsletter).mockResolvedValue(newsletter);
    vi.mocked(api.renewNewsletterAddress).mockResolvedValue(
      "curio+zzzzzzzzzzzzzzzzzzzzzzzz@mail.example"
    );
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    wrapper(<FeedSettings />);

    await user.selectOptions(
      await screen.findByLabelText("Issues of Morning Kettle"),
      "single"
    );
    expect(api.updateNewsletter).toHaveBeenCalledWith(3, { mode: "single" });
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(api.updateNewsletter).toHaveBeenCalledWith(3, { is_active: false });

    await user.click(screen.getByRole("button", { name: /New address/ }));
    expect(
      await screen.findByText("curio+zzzzzzzzzzzzzzzzzzzzzzzz@mail.example")
    ).toBeInTheDocument();
  });

  it("reads a waiting email in the reading dialog", async () => {
    vi.mocked(api.getStatus).mockResolvedValue({
      ...quietStatus,
      newsletters: true,
    });
    vi.mocked(api.getWaitingEmail).mockResolvedValue({
      title: "Please confirm your subscription",
      source: "Tidepool Notes",
      sent_at: null,
      html: '<p><a href="https://tidepool.example/confirm?token=a1&amp;list=7">Confirm</a></p>',
    });
    const user = userEvent.setup();
    wrapper(<FeedSettings />);

    await user.click(await screen.findByRole("button", { name: /Read/ }));
    const dialog = await screen.findByRole("dialog");
    const frame = await within(dialog).findByTitle(
      "Please confirm your subscription"
    );
    expect(frame.getAttribute("srcdoc")).toContain(
      'href="https://tidepool.example/confirm?token=a1&amp;list=7"'
    );
  });
});

describe("Reading dialog", () => {
  it("shows an issue in a sandbox without scripts, images through the proxy", async () => {
    vi.mocked(api.getReadingView).mockResolvedValue({
      title: "Why lighthouses still matter",
      source: "Lighthouse Essays",
      sent_at: "2026-12-28T07:30:00",
      html: '<p>Text</p><img data-src="https://essays.example/a.jpg" alt="A">',
    });
    wrapper(null);
    act(() => openReading({ kind: "article", id: 5 }));

    const frame = await screen.findByTitle("Why lighthouses still matter");
    expect(api.getReadingView).toHaveBeenCalledWith(5);
    const sandbox = frame.getAttribute("sandbox") ?? "";
    expect(sandbox).not.toContain("allow-scripts");
    expect(sandbox).toContain("allow-popups");
    const doc = frame.getAttribute("srcdoc") ?? "";
    expect(doc).toContain(proxied("https://essays.example/a.jpg"));
    expect(doc).toContain("default-src 'none'");

    await userEvent.setup().click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("builds a document that loads nothing but proxied images", () => {
    const doc = readingDocument(
      '<p onclick="x()">Hi</p><script>bad()</script><img src="https://t.example/p.gif">' +
        '<img data-src="https://e.example/i.png"><a href="javascript:x()">j</a>' +
        '<a href="https://e.example/a">a</a>',
      proxied
    );
    expect(doc).not.toContain("<script");
    expect(doc).not.toContain("onclick");
    expect(doc).not.toContain("t.example");
    expect(doc).not.toContain("javascript:");
    expect(doc).toContain(proxied("https://e.example/i.png"));
    expect(doc).toContain('rel="noopener noreferrer"');
    expect(doc).toContain('<meta name="referrer" content="no-referrer">');
  });

  it("opens a long-text issue in Curio and counts it as opened", async () => {
    vi.mocked(api.getReadingView).mockResolvedValue({
      title: "Issue",
      source: null,
      sent_at: null,
      html: "<p>Text</p>",
    });
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    function Opener() {
      const { handleClick } = useArticleActions();
      return (
        <button onClick={() => handleClick({ id: 9, link: "newsletter:abc" })}>
          Open issue
        </button>
      );
    }
    wrapper(<Opener />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Open issue" }));

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(vi.mocked(api.openArticle).mock.calls[0][0]).toBe(9);
    expect(openSpy).not.toHaveBeenCalled();
  });
});

describe("Mailbox notice", () => {
  const status = (failing: boolean): AppStatus => ({
    ...quietStatus,
    operator: {
      ai: {
        failing: false,
        error_kind: null,
        failing_since: null,
        last_success_at: null,
      },
      storage: { full: false, full_since: null },
      mailbox: {
        failing,
        error_kind: failing ? "login_refused" : null,
        failing_since: failing ? "2026-12-28T06:00:00" : null,
        last_success_at: null,
      },
    },
  });

  it("tells administrators what is wrong with the mailbox", () => {
    render(<ServiceNotices status={status(true)} />);
    expect(
      screen.getByText(/newsletter mailbox has been failing/)
    ).toBeInTheDocument();
    expect(
      screen.getByText("The mail server refuses the user name or password.")
    ).toBeInTheDocument();
  });

  it("stays away while the mailbox works", () => {
    const { container } = render(<ServiceNotices status={status(false)} />);
    expect(container).toBeEmptyDOMElement();
  });
});

