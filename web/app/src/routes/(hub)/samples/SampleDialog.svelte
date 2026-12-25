<script lang="ts">
  import { createMutation } from '@tanstack/svelte-query';
  import { untrack } from 'svelte';

  import { goto } from '$app/navigation';
  import { ApiError } from '$lib/api/client';
  import type { SampleChoice } from '$lib/api/generated';
  import { mutations } from '$lib/api/queries';
  import { Button, Dialog, Field, TextBox } from '@voxel/kit';
  import { randomId } from '@voxel/kit/random-id';

  import { type SampleAction, useSamples } from './directory.svelte';
  import ProcedureFields from './ProcedureFields.svelte';
  import Properties from './Properties.svelte';
  import SampleChoices from './SampleChoices.svelte';

  let { action }: { action: SampleAction } = $props();
  const directory = useSamples();
  const cancelId = $props.id();
  const create = createMutation(() => mutations.createSample);
  const edit = createMutation(() => mutations.editSample);
  const archive = createMutation(() => mutations.archiveSample);
  const link = createMutation(() => mutations.linkParent);
  const record = createMutation(() => mutations.recordProcedure);
  const titles = {
    new: 'New sample',
    derive: 'Create derived sample',
    edit: 'Edit sample',
    link: 'Link existing parent',
    archive: 'Archive sample?',
    procedure: 'Record procedure'
  };
  const labels = {
    new: 'Create sample',
    derive: 'Create sample',
    edit: 'Save',
    link: 'Link parent',
    archive: 'Archive sample',
    procedure: 'Record procedure'
  };
  const initial = untrack(() => action);
  const { kind } = initial;
  const sample = kind === 'new' ? undefined : initial.sample;
  let name = $state(kind === 'new' ? (initial.name ?? '') : kind === 'edit' ? initial.sample.name : '');
  let parents = $state<SampleChoice[]>(kind === 'derive' && sample ? [sample] : []);
  let properties = $state<Properties>();
  let procedure = $state<ProcedureFields>();
  let saving = $state(false);
  let error = $state('');
  const changed = $derived(
    sample && (sample.id !== directory.selected || sample.revision !== directory.record.data?.revision)
  );
  const ready = $derived.by(() => {
    if (saving || changed) return false;
    if (kind === 'archive') return true;
    if (kind === 'link') return parents.length === 1;
    if (kind === 'procedure') return !!procedure?.ready();
    return name.trim().length > 0 && !!properties?.ready();
  });

  // Reuse the Hub journal key if an identical submission lost its response.
  let last = '';
  let key = '';
  function headers(payload: unknown) {
    const body = JSON.stringify(payload);
    if (last !== body) key = randomId();
    last = body;
    return { 'Idempotency-Key': key };
  }

  function close() {
    if (!saving) directory.dialog = undefined;
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    if (!ready) return;
    error = '';
    saving = true;
    let created: string | undefined;
    try {
      if (action.kind === 'archive') {
        const path = { row_id: action.sample.id };
        await archive.mutateAsync({ path, headers: headers(path) });
      } else if (action.kind === 'link') {
        const path = { sample_id: action.sample.id, parent_id: parents[0].id };
        await link.mutateAsync({ path, headers: headers(path) });
      } else if (action.kind === 'procedure') {
        const body = procedure!.read();
        await record.mutateAsync({ body, headers: headers(body) });
      } else if (action.kind === 'edit') {
        const { metadata } = properties!.read();
        const body = { name: name.trim() === action.sample.name ? undefined : name.trim(), metadata };
        if (body.name || Object.keys(metadata).length)
          await edit.mutateAsync({ path: { row_id: action.sample.id }, body, headers: headers(body) });
      } else {
        const body = { name: name.trim(), ...properties!.read(), parents: parents.map((s) => s.id) };
        created = (await create.mutateAsync({ body, headers: headers(body) })).id;
      }
    } catch (cause) {
      if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500 && cause.status !== 409) last = '';
      error = cause instanceof Error ? cause.message : 'Could not save the record.';
      return;
    } finally {
      saving = false;
    }
    if (directory.dialog !== action) return;
    close();
    if (created) {
      if (directory.overlay) directory.hide();
      await goto(directory.href(created));
    }
  }
</script>

<Dialog.Root
  open
  onOpenChange={(open) => {
    if (!open) close();
  }}
>
  <Dialog.Content
    size="sm"
    class="grid-cols-1"
    showCloseButton={false}
    escapeKeydownBehavior={saving ? 'ignore' : 'close'}
    interactOutsideBehavior={saving ? 'ignore' : 'close'}
    onOpenAutoFocus={(event) => {
      if (kind === 'archive') {
        event.preventDefault();
        document.getElementById(cancelId)?.focus();
      }
    }}
  >
    <Dialog.Header>
      <Dialog.Title>{titles[kind]}</Dialog.Title>
      {#if sample && kind === 'archive'}
        <Dialog.Description class="wrap-anywhere">
          Remove <strong>{sample.name}</strong> from the directory and sample pickers? Its history and lineage will remain
          available. Archiving cannot be undone here.
        </Dialog.Description>
      {:else if sample && kind === 'link'}
        <Dialog.Description class="wrap-anywhere"
          >Choose the sample that {sample.name} came from. A parent link cannot be removed here.</Dialog.Description
        >
      {:else if sample && kind === 'procedure'}
        <Dialog.Description class="wrap-anywhere">{sample.name}</Dialog.Description>
      {/if}
    </Dialog.Header>
    <form class="@container grid grid-cols-1 gap-4" onsubmit={submit} oninput={() => (error = '')}>
      <fieldset disabled={saving} class="grid min-w-0 grid-cols-1 gap-4 wrap-anywhere">
        {#if kind === 'procedure' && sample}
          <ProcedureFields {sample} bind:this={procedure} />
        {:else if kind === 'link' && sample}
          <Field.Rows>
            <Field.Row label="Parent">
              <SampleChoices
                label="Parent"
                single
                bind:selected={parents}
                exclude={[sample.id, ...sample.parents.map((p) => p.id), ...sample.children.map((p) => p.id)]}
              />
            </Field.Row>
          </Field.Rows>
        {:else if kind !== 'archive'}
          <Field.Rows>
            <Field.Row label="Name">
              <TextBox live required aria-label="Name" value={name} onChange={(value) => (name = value)} />
            </Field.Row>
            <Properties kind="sample" existing={kind === 'edit' ? sample : undefined} bind:this={properties} />
            {#if kind !== 'edit'}
              <Field.Row label="Parents">
                <SampleChoices
                  label="Parents"
                  bind:selected={parents}
                  fixed={kind === 'derive' ? sample?.id : undefined}
                />
              </Field.Row>
            {/if}
          </Field.Rows>
        {/if}
      </fieldset>
      <p role="alert" class="text-sm wrap-anywhere text-danger-fg empty:hidden">
        {changed && !saving ? 'This sample changed. Close and reopen to use the latest record.' : error}
      </p>
      <Dialog.Footer>
        <Button id={cancelId} type="button" variant="secondary" disabled={saving} onclick={close}>Cancel</Button>
        <Button type="submit" variant={kind === 'archive' ? 'danger' : 'default'} disabled={!ready} loading={saving}
          >{labels[kind]}</Button
        >
      </Dialog.Footer>
    </form>
  </Dialog.Content>
</Dialog.Root>
