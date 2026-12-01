import { CircleAlert, OctagonX, TriangleAlert } from '../../icons';

/** What is wrong with a field's value. An instrument alert has this form. `fatal` and `error` show in the danger
 * color, `warning` in the warning color. */
export interface FieldProblem {
  level: 'fatal' | 'error' | 'warning';
  msg: string;
}

/** How a field shows each level: its icon, its text color, and the mark that the controls inside it take their
 * outline from. */
export const PROBLEM_LOOKS = {
  fatal: { icon: OctagonX, text: 'text-danger-fg', mark: 'error' },
  error: { icon: CircleAlert, text: 'text-danger-fg', mark: 'error' },
  warning: { icon: TriangleAlert, text: 'text-warning-fg', mark: 'warning' }
} as const;
