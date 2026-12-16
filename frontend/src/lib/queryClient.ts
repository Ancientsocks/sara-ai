import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "./api";

// One client for the whole app. It is cleared whenever the signed-in account
// changes so one user's cached responses (models, conversations, files,
// providers) are never shown to the next user in the same browser.
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: (failureCount, error) => {
        if (error instanceof ApiError && error.status > 0 && error.status < 500) return false;
        return failureCount < 1;
      },
    },
  },
});
