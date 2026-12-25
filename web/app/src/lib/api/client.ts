import { QueryClient } from '@tanstack/svelte-query';

import type { Issue } from '@voxel/kit/failures';

import { VoxelSdk, type ProblemDetails } from './generated';
import { Operator } from './operator.svelte';

export type Unsub = () => void;
export type HttpMethod = 'GET' | 'POST' | 'PATCH' | 'DELETE' | 'PUT';

function requestKey(request: Request) {
  const url = new URL(request.url);
  return { method: request.method as HttpMethod, path: url.pathname.slice('/api'.length) + url.search };
}

type ApiProblem = Omit<ProblemDetails, 'errors'> & { errors: Issue[] };

/**
 * A non-2xx response, or no answer (`status` 0). `problem` is the answer's problem details, null without an answer or
 * for a body that is not one.
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly problem: ApiProblem | null,
    message: string,
    readonly method: HttpMethod,
    readonly path: string
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/**
 * The problem details in a failed answer's body, or null for a body that is not one. The server leaves out an issue's
 * `detail` when it has none, so each issue gets `null` there.
 */
function parseProblem(body: unknown): ApiProblem | null {
  const problem = body as ProblemDetails | null;
  if (typeof problem?.title !== 'string' || typeof problem.status !== 'number' || !Array.isArray(problem.errors)) {
    return null;
  }
  return {
    ...problem,
    errors: problem.errors.map((issue) => ({
      ...issue,
      loc: issue.loc ?? [],
      cause: issue.cause ?? [],
      detail: issue.detail ?? null
    }))
  };
}

/**
 * The HTTP routes of the server that served this window, under `/api`: its stations, its stores and folder layouts,
 * its samples and procedures. 1 for each window. Each call carries the window's operator.
 */
export class Api extends VoxelSdk {
  constructor() {
    // Generated query keys and SDK operations both use the generated client's configuration.
    super();
    const { client } = this;
    client.setConfig({ baseUrl: globalThis.location?.origin });

    client.interceptors.request.use((request) => {
      if (Operator.id) {
        request.headers.set('Vxl-Operator', Operator.id);
        request.headers.set('Vxl-Operator-Name', encodeURIComponent(Operator.name));
      }
      return request;
    });

    client.interceptors.response.use((response, request) => {
      if (response.ok) {
        const { method, path } = requestKey(request);
        for (const callback of this.#successHandlers) callback(method, path);
      }
      return response;
    });
    client.interceptors.error.use((error, response, request) => {
      // Keep local request construction and response parsing errors intact.
      if (!request || response?.ok) return error;
      const problem = parseProblem(error);
      const message =
        problem?.detail || problem?.title || (response ? `HTTP ${response.status}` : 'The server did not answer.');
      const { method, path } = requestKey(request);
      return new ApiError(response?.status ?? 0, problem, message, method, path);
    });
  }

  readonly #successHandlers = new Set<(method: HttpMethod, path: string) => void>();

  /** Called after each request that the server answered without an error. */
  onSuccess(callback: (method: HttpMethod, path: string) => void): Unsub {
    this.#successHandlers.add(callback);
    return () => this.#successHandlers.delete(callback);
  }

  /** Whether the server answers at all: it does while 1 of its stations is offline. */
  async answers(): Promise<boolean> {
    try {
      return (await fetch('/api')).ok;
    } catch {
      return false;
    }
  }
}

// This app runs client-side. Loaders, models and components share one SDK and cache per window.
export const api = new Api();
export const queryClient = new QueryClient({
  // A local Voxel server can answer even when the browser reports being offline.
  defaultOptions: {
    queries: { networkMode: 'always', retry: false, refetchOnWindowFocus: false },
    mutations: { networkMode: 'always', retry: false }
  }
});
