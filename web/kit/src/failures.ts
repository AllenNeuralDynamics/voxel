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
