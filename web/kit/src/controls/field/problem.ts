import { CircleAlert, OctagonX, TriangleAlert } from '../../icons';

/** Field-level validation shared by Field.Row and Field.Stack. Fatal and error use the same danger outline. */
export interface FieldProblem {
  level: 'fatal' | 'error' | 'warning';
  msg: string;
}

/** The mark is inherited by controls through the enclosing field’s data-problem attribute. */
export const PROBLEM_LOOKS = {
  fatal: { icon: OctagonX, text: 'text-danger-fg', mark: 'error' },
  error: { icon: CircleAlert, text: 'text-danger-fg', mark: 'error' },
  warning: { icon: TriangleAlert, text: 'text-warning-fg', mark: 'warning' }
} as const;
