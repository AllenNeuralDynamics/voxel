<script lang="ts">
  import { createMutation, createQuery } from '@tanstack/svelte-query';
  import { untrack } from 'svelte';

  import { Operator } from '$lib/api/operator.svelte';
  import { mutations, queries } from '$lib/api/queries';
  import type { Station } from '$lib/models/station.svelte';
  import { OperatorName } from '$lib/ui/operator.svelte';
  import { shortTime } from '$lib/ui/time';
  import { Avatar, Button, Combobox, Dialog } from '@voxel/kit';

  let { station }: { station?: Station } = $props();
  // The Station layout is keyed by station ID. Hub windows register directly.
  const stationId = untrack(() => station?.id);
  const directory = stationId
    ? createQuery(() => ({ ...queries.stationPeople(stationId), enabled: OperatorName.open }))
    : createQuery(() => ({ ...queries.people(), enabled: OperatorName.open, staleTime: 0 }));
  const addAtStation = createMutation(() => mutations.stationPerson);
  const addAtHub = createMutation(() => mutations.person);
  const saving = $derived(addAtStation.isPending || addAtHub.isPending);

  const name = $derived(Operator.name);
  const since = $derived(shortTime(new Date(Operator.since)));
  const known = $derived(directory.data ?? []);
  const people = $derived(new Map(known.map((person) => [person.id, person])));
  let draft = $state<string>();
  const selected = $derived(draft ?? people.get(Operator.id)?.merged_into ?? Operator.id);
  const person = $derived(people.get(selected));
  const refused = $derived(
    person && 'registration' in person && person.registration === 'refused' ? person : undefined
  );

  // Keep the browser's operator when this replica hasn't received them yet.
  const options = $derived.by(() => {
    const offered = known
      .filter(
        (row) => !row.merged_into && row.left_at == null && !('registration' in row && row.registration === 'refused')
      )
      .map((row) => row.id);
    return Operator.id && !people.has(Operator.id) ? [...offered, Operator.id] : offered;
  });

  $effect(() => {
    if (!OperatorName.open) draft = undefined;
  });

  function add(name: string) {
    if (saving) return;
    const body = { name };
    function onSuccess(created: { id: string }) {
      if (OperatorName.open) draft = created.id;
    }
    if (stationId) addAtStation.mutate({ path: { station_id: stationId }, body }, { onSuccess });
    else addAtHub.mutate({ body }, { onSuccess });
  }

  const canSave = $derived(!saving && options.includes(selected));
  function save() {
    if (!canSave) return;
    Operator.set({ id: selected, name: person?.name ?? Operator.name });
    OperatorName.open = false;
  }
</script>

<li class="px-1 py-0.5">
  <button
    type="button"
    class="flex w-full items-center justify-center rounded-xl py-2 hover:bg-tint focus-visible:outline-2 focus-visible:outline-focus"
    title={name || 'No name given'}
    aria-label={name ? `Using this station: ${name}` : 'No name given'}
    onclick={() => OperatorName.show()}
  >
    {#if name}
      <Avatar {name} />
    {:else}
      <Avatar name="?" tone="neutral" />
    {/if}
  </button>
</li>

<Dialog.Root bind:open={() => OperatorName.open, (value) => (OperatorName.open = value)}>
  <Dialog.Content
    size="sm"
    showCloseButton={false}
    onOpenAutoFocus={(event) => {
      event.preventDefault();
      document.getElementById('operator-name')?.focus();
    }}
  >
    <Dialog.Header>
      <Dialog.Title>Who is using this station?</Dialog.Title>
      <Dialog.Description>Your name goes on the runs and changes you make. Pick it, or add it.</Dialog.Description>
    </Dialog.Header>
    <form
      class="contents"
      onsubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      <Combobox
        id="operator-name"
        value={selected}
        disabled={saving}
        {options}
        formatLabel={(id) => people.get(id)?.name ?? (id === Operator.id ? Operator.name : id)}
        placeholder={refused?.name ?? 'Type your name'}
        aria-label="Your name"
        onChange={(value) => (draft = value)}
        onCreate={add}
      />
      {#if refused}
        <p class="text-sm text-danger-fg">Registration refused. {refused.refusal ?? ''}</p>
      {:else if name}
        <p class="text-sm text-fg-muted">{name}, since {since}</p>
      {/if}
      <Dialog.Footer>
        <Button type="button" variant="secondary" onclick={() => (OperatorName.open = false)}>Cancel</Button>
        <Button type="submit" disabled={!canSave}>Save</Button>
      </Dialog.Footer>
    </form>
  </Dialog.Content>
</Dialog.Root>
