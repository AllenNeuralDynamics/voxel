<script lang="ts">
  import { Operator } from '$lib/core/operator.svelte';
  import { OperatorName } from '$lib/ui/operator.svelte';
  import { Avatar, Button, Dialog, TextBox } from '@voxel/kit';

  // Who uses the station in this browser: the rail avatar, and the dialog that it opens. The dialog opens by itself
  // when the page loads with no name (see OperatorName). Cancel, Esc and a click outside keep what is set; Save with an empty field
  // removes the name.
  const name = $derived(Operator.name);
  const since = $derived(new Date(Operator.since).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));

  function save(): void {
    Operator.set(OperatorName.draft);
    OperatorName.open = false;
  }
</script>

<li class="px-1.5 py-0.5">
  <button
    type="button"
    class="flex h-14 w-full items-center justify-center rounded-xl hover:bg-tint focus-visible:outline-2 focus-visible:outline-focus"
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
      <Dialog.Description>Your name goes on the runs and changes you make.</Dialog.Description>
    </Dialog.Header>
    <form
      class="contents"
      onsubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      <TextBox
        id="operator-name"
        live
        value={OperatorName.draft}
        placeholder="Your name"
        aria-label="Your name"
        onChange={(value) => (OperatorName.draft = value)}
      />
      {#if name}
        <p class="text-sm text-fg-muted">{name}, since {since}</p>
      {/if}
      <Dialog.Footer>
        <Button type="button" variant="secondary" onclick={() => (OperatorName.open = false)}>Cancel</Button>
        <Button type="submit">Save</Button>
      </Dialog.Footer>
    </form>
  </Dialog.Content>
</Dialog.Root>
