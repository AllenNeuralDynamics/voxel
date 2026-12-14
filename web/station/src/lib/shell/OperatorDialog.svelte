<script lang="ts">
  import { getVoxelStation } from '$lib/context.svelte';
  import { Operator, type Person } from '$lib/core/operator.svelte';
  import { OperatorName } from '$lib/ui/operator.svelte';
  import { shortTime } from '$lib/ui/time';
  import { Avatar, Button, Combobox, Dialog } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';

  // Who uses the station in this browser: the rail avatar, and the dialog that it opens. The dialog opens by itself
  // when the page loads with nobody picked (see OperatorName). Typing filters the station's people; a new name adds a
  // person. Cancel, Esc and a click outside keep who is picked.
  const station = getVoxelStation();
  const name = $derived(Operator.name);
  const since = $derived(shortTime(new Date(Operator.since)));
  let people = $state<Person[]>([]);
  let draft = $state(Operator.id);

  // Someone merged into another person shows as that person; a person who left is not offered. The person picked in
  // this browser stays an option, even at a station that has not received them yet: their next call adds them there.
  const names = $derived(new Map(people.map((person) => [person.id, person.name])));
  const options = $derived.by(() => {
    const offered = people
      .filter((person) => person.merged_into === null && person.left_at === null)
      .map((person) => person.id);
    return Operator.id && !names.has(Operator.id) ? [...offered, Operator.id] : offered;
  });

  $effect(() => {
    if (!OperatorName.open || !station.id) return;
    draft = Operator.id;
    reportFailure(
      station.client.get<Person[]>(`/stations/${station.id}/people`).then((found) => {
        people = found;
        const now = found.find((person) => person.id === Operator.id);
        if (now?.merged_into) draft = now.merged_into;
      })
    );
  });

  async function add(text: string): Promise<void> {
    try {
      const person = await station.client.post<Person>(`/stations/${station.id}/people`, { name: text });
      people = [...people, person];
      draft = person.id;
    } catch (error) {
      reportFailure(error);
    }
  }

  function save(): void {
    // The station's name for them, which the lab may have changed; the name kept here when the station has none yet
    Operator.set({ id: draft, name: names.get(draft) ?? Operator.name });
    OperatorName.open = false;
  }
</script>

<li class="px-1.5 py-0.5">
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
        value={draft}
        {options}
        formatLabel={(id) => names.get(id) ?? (id === Operator.id ? Operator.name : id)}
        placeholder="Type your name"
        aria-label="Your name"
        onChange={(value) => (draft = value)}
        onCreate={(text) => void add(text)}
      />
      {#if name}
        <p class="text-sm text-fg-muted">{name}, since {since}</p>
      {/if}
      <Dialog.Footer>
        <Button type="button" variant="secondary" onclick={() => (OperatorName.open = false)}>Cancel</Button>
        <Button type="submit" disabled={!draft}>Save</Button>
      </Dialog.Footer>
    </form>
  </Dialog.Content>
</Dialog.Root>
