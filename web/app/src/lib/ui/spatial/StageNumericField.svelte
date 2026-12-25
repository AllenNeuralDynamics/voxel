<script lang="ts">
  import { Button, NumberBox } from '@voxel/kit';
  import { Crosshair } from '@voxel/kit/icons';

  import type { SpatialUnit } from './units';

  interface Props {
    /** Where the stage is on this field's axis, in µm. */
    position: number | undefined;
    unit: SpatialUnit;
    value: number | null | undefined;
    onChange: (value: number) => unknown;
    onEditStart?: () => () => void;
    min?: number | null;
    max?: number | null;
    prefix?: string;
    disabled?: boolean;
    'aria-label'?: string;
  }

  let { position, unit, value, onChange, disabled = false, ...fieldProps }: Props = $props();

  function useStagePosition() {
    if (disabled || position === undefined || Object.is(value, position)) return;
    onChange(position);
  }
</script>

<NumberBox {value} {onChange} suffix={unit.label} {...unit.input} {disabled} {...fieldProps}>
  <Button
    variant="ghost"
    size="icon-sm"
    class="h-full rounded-none border-0 text-fg-muted focus-visible:ring-offset-0 focus-visible:ring-inset"
    disabled={disabled || position === undefined}
    aria-label="Use the stage position"
    title="Use the stage position"
    onclick={useStagePosition}
  >
    <Crosshair class="size-3.5" />
  </Button>
</NumberBox>
