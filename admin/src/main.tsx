import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router-dom";

import "./styles.css";
import { router } from "./routes";

/**
 * React Query is the data layer (recorded in README with the reasoning).
 *
 * The settings below are what this admin actually needs:
 *  - `retry: false` — a 401 is already turned into a login redirect by the api
 *    client, and retrying a 422 three times only delays the error message.
 *  - a short `staleTime` — an operator switching between Config and Preview
 *    should not refetch the version list every time, but must never be looking
 *    at a config that was published a minute ago by someone else.
 */
const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: false, staleTime: 15_000, refetchOnWindowFocus: true },
    mutations: { retry: false },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
