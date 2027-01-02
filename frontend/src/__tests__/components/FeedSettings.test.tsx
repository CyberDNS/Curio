import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import FeedSettings from "../../components/Settings/FeedSettings";
import * as api from "../../services/api";

// Mock the API module
vi.mock("../../services/api", () => ({
  getFeeds: vi.fn(),
  getWorthSubscribing: vi.fn().mockResolvedValue(null),
  // A server without a newsletter mailbox
  getStatus: vi.fn().mockResolvedValue({ newsletters: false }),
  createFeed: vi.fn(),
  updateFeed: vi.fn(),
  deleteFeed: vi.fn(),
  fetchFeeds: vi.fn(),
  getTopicOptions: vi.fn().mockResolvedValue({
    service: { name: "Bing News", url: "https://www.bing.com/news", provider: "Microsoft" },
    languages: [],
    regions: [],
    default_language: null,
    daily_articles: 20,
  }),
  previewTopic: vi.fn(),
  getFeedListSummary: vi.fn().mockResolvedValue({
    exported: 2,
    personal: 0,
    newsletters: 0,
    topics: 0,
    news_sitemaps: 0,
  }),
  exportFeedList: vi.fn(),
  previewFeedList: vi.fn(),
  importFeedList: vi.fn(),
}));

describe("FeedSettings", () => {
  let queryClient: QueryClient;

  const mockFeeds = [
    {
      id: 1,
      url: "https://example.com/feed1.xml",
      title: "Test Feed 1",
      source_title: "Test Source 1",
      description: "Test description 1",
      is_active: true,
      fetch_interval: 60,
      last_fetched: null,
      created_at: "2024-01-01T00:00:00Z",
      updated_at: "2024-01-01T00:00:00Z",
    },
    {
      id: 2,
      url: "https://example.com/feed2.xml",
      title: "Test Feed 2",
      source_title: "Test Source 2",
      description: "Test description 2",
      is_active: true,
      fetch_interval: 60,
      last_fetched: null,
      created_at: "2024-01-01T00:00:00Z",
      updated_at: "2024-01-01T00:00:00Z",
    },
  ];

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: {
        queries: {
          retry: false,
        },
      },
    });
    vi.clearAllMocks();
  });

  const renderComponent = () => {
    return render(
      <QueryClientProvider client={queryClient}>
        <FeedSettings />
      </QueryClientProvider>
    );
  };

  describe("Names", () => {
    it("shows the typed name of a source without its own", async () => {
      vi.mocked(api.getFeeds).mockResolvedValue([
        { ...mockFeeds[0], title: null, source_title: "Typed Name" },
        { ...mockFeeds[1], title: null, source_title: null },
      ]);
      renderComponent();

      expect(
        await screen.findByRole("heading", { name: "Typed Name" })
      ).toBeInTheDocument();
      expect(screen.getAllByText("Untitled Feed")).toHaveLength(1);
    });
  });

  describe("Long addresses", () => {
    it("keeps all buttons and truncates a very long address", async () => {
      const longUrl = "https://example.com/" + "a".repeat(200) + ".xml";
      vi.mocked(api.getFeeds).mockResolvedValue([
        {
          ...mockFeeds[0],
          url: longUrl,
          failing_since: "2024-01-01T00:00:00Z",
          last_error: "Could not load " + longUrl,
        },
      ] as never);

      renderComponent();

      const address = await screen.findByText(longUrl);
      expect(address).toHaveClass("truncate");
      expect(address.parentElement).toHaveClass("min-w-0");
      expect(screen.getByTitle("Edit feed")).toBeInTheDocument();
      expect(screen.getByTitle("Fetch this feed")).toBeInTheDocument();
      expect(screen.getByTitle("Delete feed").parentElement).toHaveClass(
        "shrink-0"
      );
    });
  });

  describe("Feed Deletion", () => {
    it("should successfully delete a feed when user confirms", async () => {
      // Setup
      vi.mocked(api.getFeeds).mockResolvedValue(mockFeeds);
      vi.mocked(api.deleteFeed).mockResolvedValue(undefined);

      // Mock window.confirm to return true
      const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

      const user = userEvent.setup();

      // Render
      renderComponent();

      // Wait for feeds to load
      await waitFor(() => {
        expect(screen.getByText("Test Feed 1")).toBeInTheDocument();
      });

      // Find and click delete button for the first feed
      const deleteButtons = screen.getAllByTitle("Delete feed");
      expect(deleteButtons.length).toBe(2);

      await user.click(deleteButtons[0]);

      // Verify confirmation dialog was shown
      expect(confirmSpy).toHaveBeenCalledWith('Delete feed "Test Feed 1"?');

      // Verify deleteFeed was called with correct ID
      await waitFor(() => {
        expect(api.deleteFeed).toHaveBeenCalled();
        const callArgs = vi.mocked(api.deleteFeed).mock.calls[0];
        expect(callArgs[0]).toBe(1);
      });

      confirmSpy.mockRestore();
    });

    it("should not delete feed when user cancels confirmation", async () => {
      // Setup
      vi.mocked(api.getFeeds).mockResolvedValue(mockFeeds);
      vi.mocked(api.deleteFeed).mockResolvedValue(undefined);

      // Mock window.confirm to return false
      const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);

      const user = userEvent.setup();

      // Render
      renderComponent();

      // Wait for feeds to load
      await waitFor(() => {
        expect(screen.getByText("Test Feed 1")).toBeInTheDocument();
      });

      // Find and click delete button
      const deleteButtons = screen.getAllByTitle("Delete feed");
      await user.click(deleteButtons[0]);

      // Verify confirmation was shown
      expect(confirmSpy).toHaveBeenCalled();

      // Verify deleteFeed was NOT called
      expect(api.deleteFeed).not.toHaveBeenCalled();

      confirmSpy.mockRestore();
    });

    it("should handle feed deletion errors gracefully", async () => {
      // Setup
      vi.mocked(api.getFeeds).mockResolvedValue(mockFeeds);
      vi.mocked(api.deleteFeed).mockRejectedValue(
        new Error("Failed to delete feed")
      );

      // Mock window.confirm to return true
      const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

      // Mock console.error to suppress error output in test
      const consoleErrorSpy = vi
        .spyOn(console, "error")
        .mockImplementation(() => {});

      const user = userEvent.setup();

      // Render
      renderComponent();

      // Wait for feeds to load
      await waitFor(() => {
        expect(screen.getByText("Test Feed 1")).toBeInTheDocument();
      });

      // Click delete button
      const deleteButtons = screen.getAllByTitle("Delete feed");
      await user.click(deleteButtons[0]);

      // Verify deleteFeed was called
      await waitFor(() => {
        expect(api.deleteFeed).toHaveBeenCalled();
        const callArgs = vi.mocked(api.deleteFeed).mock.calls[0];
        expect(callArgs[0]).toBe(1);
      });

      // Feed should still be visible since deletion failed
      expect(screen.getByText("Test Feed 1")).toBeInTheDocument();

      confirmSpy.mockRestore();
      consoleErrorSpy.mockRestore();
    });

    it("should disable delete button while deletion is in progress", async () => {
      // Setup - make deleteFeed take some time
      let resolveDelete: () => void;
      const deletePromise = new Promise<void>((resolve) => {
        resolveDelete = resolve;
      });

      vi.mocked(api.getFeeds).mockResolvedValue(mockFeeds);
      vi.mocked(api.deleteFeed).mockReturnValue(deletePromise);

      const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

      const user = userEvent.setup();

      // Render
      renderComponent();

      // Wait for feeds to load
      await waitFor(() => {
        expect(screen.getByText("Test Feed 1")).toBeInTheDocument();
      });

      // Click delete button
      const deleteButtons = screen.getAllByTitle("Delete feed");
      await user.click(deleteButtons[0]);

      // Button should be disabled while deletion is in progress
      await waitFor(() => {
        expect(deleteButtons[0]).toBeDisabled();
      });

      // Resolve the deletion
      resolveDelete!();

      await waitFor(() => {
        expect(api.deleteFeed).toHaveBeenCalled();
      });

      confirmSpy.mockRestore();
    });
  });

  describe("Full text setting", () => {
    it("is on for a source and can be switched off in the edit form", async () => {
      const user = userEvent.setup();
      vi.mocked(api.getFeeds).mockResolvedValue([mockFeeds[0]]);
      vi.mocked(api.updateFeed).mockResolvedValue({
        ...mockFeeds[0],
        load_full_text: false,
      });
      renderComponent();

      await user.click(await screen.findByTitle("Edit feed"));
      const toggle = screen.getByRole("checkbox", {
        name: "Load full text of short articles",
      });
      expect(toggle).toBeChecked();

      await user.click(toggle);
      await user.click(screen.getByRole("button", { name: "Save Changes" }));

      await waitFor(() =>
        expect(api.updateFeed).toHaveBeenCalledWith(
          1,
          expect.objectContaining({ load_full_text: false })
        )
      );
    });

    it("shows a source switched off as off", async () => {
      const user = userEvent.setup();
      vi.mocked(api.getFeeds).mockResolvedValue([
        { ...mockFeeds[0], load_full_text: false },
      ]);
      renderComponent();

      await user.click(await screen.findByTitle("Edit feed"));

      expect(
        screen.getByRole("checkbox", {
          name: "Load full text of short articles",
        })
      ).not.toBeChecked();
    });
  });
});
