/** What a failure is about, when the error does not say. */
export interface FailureSubject {
  device?: string;
  channel?: string;
  /** A routing dimension. */
  dimension?: string;
  task?: string;
  run?: string;
}

export interface ReportOptions {
  /** Show a toast too. Work that runs in the background passes `false`. */
  toast?: boolean;
  /** What the user tried to do, for example "Turn on Laser 488". The error text becomes the detail. */
  title?: string;
  subject?: FailureSubject;
}

type FailureHandler = (error: unknown, options: ReportOptions) => void;

let handler: FailureHandler = (error) => console.error(error);

/** Install the application-wide reporter, replacing the previous handler. Failures go to the console until one is installed. */
export function handleFailures(next: FailureHandler): void {
  handler = next;
}

/** Report a caught error or observe a promise for rejection. Passing undefined is a no-op, so optional calls can be passed directly. */
export function reportFailure(failure: unknown, options: ReportOptions = {}): void {
  if (isThenable(failure)) failure.then(undefined, (error: unknown) => handler(error, options));
  else if (failure !== undefined) handler(failure, options);
}

function isThenable(value: unknown): value is PromiseLike<unknown> {
  return typeof (value as PromiseLike<unknown> | null)?.then === 'function';
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** 1 error of a chain, as the server sends it: the name of its type and its text, which can be empty. */
export interface ErrorInfo {
  type: string;
  message: string;
}

/**
 * Something that is wrong, as the server sends it. `code` names its kind, such as `request.rejected`: an app acts on
 * the code, never on the text. `msg` is the sentence a person reads, without the text of the error behind it; that
 * error is in `cause`. `loc` is the place it is about, such as `['plan', 2]`, and empty when it is about no place.
 * `detail` holds more for a person who looks closer, such as a traceback.
 */
export interface Issue {
  code: string;
  level: 'fatal' | 'error' | 'warning';
  msg: string;
  loc: (string | number)[];
  /** The chain of the error behind it, outermost first. Empty when none is. */
  cause: ErrorInfo[];
  detail: string | null;
}

/**
 * The line a person reads for a chain of errors, outermost first: `Type: text` for each error, or only `Type` for one
 * without text, such as `ConnectionError: no answer on COM3: TimeoutError`. The server's `describe_chain` writes the
 * same line.
 */
export function describeChain(chain: readonly ErrorInfo[]): string {
  return chain.map(({ type, message }) => (message ? `${type}: ${message}` : type)).join(': ');
}
