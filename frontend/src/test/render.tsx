/**
 * Renders a page or component the way the app does: with a fresh
 * QueryClient, a router at the given path and the newspaper date context.
 */
import type { ReactElement } from "react";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { NewspaperProvider } from "../contexts/NewspaperContext";

interface RenderPageOptions {
  /** The URL the router starts at, e.g. "/category/technology" */
  route?: string;
  /** The route pattern the element is mounted at, e.g. "/category/:slug" */
  path?: string;
  /** Extra routes, e.g. a login page to land on */
  extraRoutes?: ReactElement;
  /** The client of an earlier render, to keep its cache (navigating back) */
  queryClient?: QueryClient;
}

export function createTestQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: Infinity },
      mutations: { retry: false },
    },
  });
}

export function renderPage(
  ui: ReactElement,
  {
    route = "/",
    path = "*",
    extraRoutes,
    queryClient = createTestQueryClient(),
  }: RenderPageOptions = {}
) {
  const user = userEvent.setup();
  const result = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]}>
        <NewspaperProvider>
          <Routes>
            <Route path={path} element={ui} />
            {extraRoutes}
          </Routes>
        </NewspaperProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
  return { ...result, queryClient, user };
}
