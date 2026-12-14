<script lang="ts">
  import DocsHeader from '$lib/DocsHeader.svelte';
  import { Button, Checkbox, Choice, Combobox, RadioBar, RadioList, Select, Switch } from '@voxel/kit';
  import { Monitor, Moon, Sun } from '@voxel/kit/icons';
  import { BoolModel, EnumeratedModel } from '@voxel/kit/models';

  import { styles } from '../guide-styles';

  const CHANNELS = ['DAPI', 'GFP', 'RFP', 'Cy5'];

  let commits = $state<Record<string, number>>({});
  function track(name: string) {
    return () => {
      commits[name] = (commits[name] ?? 0) + 1;
    };
  }

  const format = new EnumeratedModel('mono', ['mono', 'rgb', 'rgba'], { onPatch: track('choice') });
  const binning = new EnumeratedModel<number>(2, [1, 2, 4, 8], { onPatch: track('choice') });
  const power = new EnumeratedModel<number>(20, [5, 10, 20, 50], { onPatch: track('choice') });
  const form = new EnumeratedModel('base', ['base', 'exaspim', 'mesospim'], { onPatch: track('choice') });
  const FORMS: Record<string, string> = { base: 'Base', exaspim: 'exaSPIM metadata', mesospim: 'mesoSPIM metadata' };
  const LOOKS = ['filled', 'soft', 'plain'] as const;
  const MODE_ICONS = { light: Sun, dark: Moon, auto: Monitor };
  let place = $state<'Docked' | 'Undocked'>('Docked');
  let mode = $state<'light' | 'dark' | 'auto'>('auto');

  const enabled = new BoolModel(true, { onPatch: track('bool') });

  // People by id, as a station lists them: the box shows each name, and "Add" makes a new id
  let people = $state<Record<string, string>>({ p1: 'Ana Lopez', p2: 'Ben Okafor', p3: 'Chen Wei', p4: 'Dana Novak' });
  let person = $state('p2');
  let channel = $state<string | null>(null);
  let added = $state('');
  let nextId = 5;
  function addPerson(name: string): void {
    const id = `p${nextId++}`;
    people[id] = name;
    person = id;
    added = name;
  }

  let saved = $state<Record<string, boolean>>({ DAPI: true, GFP: true, RFP: false, Cy5: false });
  const savedCount = $derived(CHANNELS.filter((name) => saved[name]).length);

  function saveAll(on: boolean): void {
    for (const name of CHANNELS) saved[name] = on;
  }
</script>

{#snippet count(name: string)}
  <span class="text-sm text-fg-muted tabular-nums">
    {commits[name] ?? 0}
    {(commits[name] ?? 0) === 1 ? 'commit' : 'commits'}
  </span>
{/snippet}

<DocsHeader title="Choices" />

<div class={styles.body}>
  <section class={styles.section}>
    <div class="flex items-baseline justify-between px-1">
      <h2 class="text-sm text-fg-muted">Select or RadioBar</h2>
      {@render count('choice')}
    </div>
    <div class="frame-raised px-3 py-1">
      <table class={styles.table}>
        <thead class={styles.thead}>
          <tr>
            <th class="{styles.th} w-48">Select</th>
            <th class={styles.th}>RadioBar</th>
            <th class={styles.th}><span class="sr-only">Next</span></th>
          </tr>
        </thead>
        <tbody class={styles.tbody}>
          <tr>
            <td class={styles.td}><Select size="lg" model={format} class="w-36" /></td>
            <td class={styles.td}><RadioBar model={format} /></td>
            <td class="{styles.td} text-right">
              <Button variant="secondary" onclick={() => format.cycle(1)}>Next</Button>
            </td>
          </tr>
          <tr>
            <td class={styles.td}><Select size="lg" model={binning} formatLabel={(n) => `${n}×${n}`} class="w-36" /></td
            >
            <td class={styles.td}><RadioBar model={binning} display={(n) => `${n}×${n}`} /></td>
            <td class="{styles.td} text-right">
              <Button variant="secondary" onclick={() => binning.cycle(1)}>Next</Button>
            </td>
          </tr>
          <tr>
            <td class={styles.td}><Select size="lg" model={power} formatLabel={(mw) => `${mw} mW`} class="w-36" /></td>
            <td class={styles.td}><RadioBar model={power} display={(mw) => `${mw} mW`} /></td>
            <td class="{styles.td} text-right">
              <Button variant="secondary" onclick={() => power.cycle(1)}>Next</Button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section class={styles.section}>
    <h2 class={styles.heading}>Choice</h2>
    <div class="flex flex-col gap-3 frame-raised p-4">
      {#each ['28rem', '16rem', '9rem'] as width (width)}
        <div class="flex items-center gap-3">
          <span class="w-14 text-sm text-fg-muted">{width}</span>
          <div style:width>
            <Choice model={power} formatLabel={(mw) => `${mw} mW`} aria-label="Power, {width}" />
          </div>
        </div>
      {/each}
    </div>
  </section>

  <section class={styles.section}>
    <h2 class={styles.heading}>Combobox</h2>
    <div class="frame-raised px-3 py-1">
      <table class={styles.table}>
        <thead class={styles.thead}>
          <tr>
            <th class="{styles.th} w-64">Pick only</th>
            <th class="{styles.th} w-64">Pick or add (onCreate)</th>
            <th class={styles.th}>Picked</th>
          </tr>
        </thead>
        <tbody class={styles.tbody}>
          <tr>
            <td class={styles.td}>
              <Combobox
                size="lg"
                aria-label="Channel"
                options={CHANNELS}
                value={channel}
                onChange={(name) => (channel = name)}
                placeholder="Type a channel"
              />
            </td>
            <td class={styles.td}>
              <Combobox
                size="lg"
                aria-label="Person"
                options={Object.keys(people)}
                value={person}
                formatLabel={(id) => people[id] ?? id}
                onChange={(id) => (person = id)}
                onCreate={addPerson}
                placeholder="Type a name"
              />
            </td>
            <td class="{styles.td} text-sm text-fg-muted">
              {channel ?? 'No channel'}, {people[person]}{added ? `; "${added}" was added` : ''}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section class={styles.section}>
    <h2 class={styles.heading}>RadioList</h2>
    <div class="flex gap-10 frame-raised px-3 py-3">
      {#each ['sm', 'md', 'lg'] as const as size (size)}
        <div class="flex flex-col gap-1">
          <span class="text-sm text-fg-muted">{size}</span>
          <RadioList {size} model={form} display={(key) => FORMS[key]} />
        </div>
      {/each}
      <div class="flex flex-col gap-1">
        <span class="text-sm text-fg-muted">Disabled</span>
        <RadioList disabled model={form} display={(key) => FORMS[key]} />
      </div>
    </div>
  </section>

  <section class={styles.section}>
    <h2 class={styles.heading}>RadioBar looks</h2>
    <div class="frame-raised px-3 py-1">
      <table class={styles.table}>
        <thead class={styles.thead}>
          <tr>
            <th class="{styles.th} w-32">Variant</th>
            <th class={styles.th}>Text</th>
            <th class={styles.th}>Icons</th>
            <th class={styles.th}>Next to labels, as in a menu</th>
          </tr>
        </thead>
        <tbody class={styles.tbody}>
          {#each LOOKS as look (look)}
            <tr>
              <td class="{styles.td} text-fg-muted">{look}</td>
              <td class={styles.td}><RadioBar variant={look} model={format} /></td>
              <td class={styles.td}>
                <RadioBar
                  variant={look}
                  aria-label="Mode"
                  options={['light', 'dark', 'auto']}
                  value={mode}
                  onChange={(value) => (mode = value)}
                  display={(value) => MODE_ICONS[value]}
                />
              </td>
              <td class={styles.td}>
                <div
                  class="grid w-64 grid-cols-[auto_minmax(0,1fr)] items-center gap-x-4 gap-y-2 frame-floating p-2 text-sm whitespace-nowrap text-fg-muted"
                >
                  <span>Live profile</span>
                  <RadioBar
                    variant={look}
                    size="xs"
                    class="w-full"
                    aria-label="Live profile"
                    options={['Docked', 'Undocked']}
                    value={place}
                    onChange={(value) => (place = value)}
                  />
                  <span>Mode</span>
                  <RadioBar
                    variant={look}
                    size="xs"
                    class="w-full"
                    aria-label="Mode"
                    options={['light', 'dark', 'auto']}
                    value={mode}
                    onChange={(value) => (mode = value)}
                    display={(value) => MODE_ICONS[value]}
                  />
                </div>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>

  <div class="grid grid-cols-2 items-start gap-x-6">
    <section class={styles.section}>
      <div class="flex items-baseline justify-between px-1">
        <h2 class="text-sm text-fg-muted">On or off</h2>
        {@render count('bool')}
      </div>
      <div class="flex items-center gap-4 frame-raised p-4">
        <Switch size="lg" model={enabled} />
        <span class="text-base text-fg">{enabled.value ? 'On' : 'Off'}</span>
        <Button variant="secondary" class="ml-auto" onclick={() => enabled.toggle()}>Toggle the model</Button>
      </div>
    </section>

    <section class={styles.section}>
      <h2 class={styles.heading}>Checkbox</h2>
      <div class="flex flex-col gap-2 frame-raised p-4">
        <label class="flex items-center gap-2 text-base text-fg">
          <Checkbox
            size="md"
            value={savedCount === CHANNELS.length}
            indeterminate={savedCount > 0 && savedCount < CHANNELS.length}
            onChange={saveAll}
          />
          Save all channels
        </label>
        <ul class="flex flex-col gap-2 pl-6">
          {#each CHANNELS as name (name)}
            <li>
              <label class="flex items-center gap-2 text-base text-fg">
                <Checkbox size="md" value={saved[name]} onChange={(on) => (saved[name] = on)} />
                {name}
              </label>
            </li>
          {/each}
        </ul>
      </div>
    </section>
  </div>
</div>
