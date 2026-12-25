<script lang="ts">
  import { page } from '$app/state';
  import { SpimSession } from '$lib/models/instrument/spim.svelte';
  import ProfileBar from '$lib/ui/profiles/ProfileBar.svelte';
  import ProfileView from '$lib/ui/profiles/ProfileView.svelte';
  import { useInstrumentSelection } from '$lib/ui/shell/selection.svelte';
  import { buttonVariants, ObjectDiff, Section, TextArea, TextBox } from '@voxel/kit';

  const selection = useInstrumentSelection();
  const name = $derived(page.params.instrument ?? '');
  const profileId = $derived(page.params.profileId ?? '');
  // The model is of the open instrument, which may not be the one that the address names.
  const instrument = $derived(selection.instrument);
  const session = $derived(selection.session);
  const profile = $derived(instrument?.state.profile(profileId));
  // Shown as text when the instrument does not run or a run is on.
  const locked = $derived(!session || (session instanceof SpimSession && session.acquisition !== undefined));

  // Same side room as an inline box, so the text does not shift.
  const READ = 'px-1.5';

  const defaults = $derived(instrument?.defaultState.profile(profileId));
  const tasks = $derived((instrument?.state.get('plan') ?? []).filter((task) => task.profiles.includes(profileId)));
  const changed = $derived(profile && defaults ? ObjectDiff.count(profile, defaults) : null);
</script>

<ProfileBar place="profiles" label="Profiles" />

<div class="page-body flex h-full flex-col gap-5">
  {#if instrument && profile}
    <div class="flex flex-col gap-1">
      <div class="flex items-center gap-2">
        <h1 class="page-title mr-2 flex min-w-0 flex-1">
          {#if locked}
            <span class={READ}>{profile.label || profileId}</span>
          {:else}
            <TextBox
              size="inline"
              class="w-full"
              value={profile.label ?? ''}
              placeholder={profileId}
              aria-label="Label"
              onChange={(text) => session?.updateProfile(profileId, { label: text.trim() || null })}
            />
          {/if}
        </h1>
        {#if selection.canCompare && changed !== 0}
          <a
            class={buttonVariants({ variant: 'outline', size: 'xs', class: 'shrink-0' })}
            href={selection.href(name, 'config/changes')}
          >
            {changed === null ? 'Not in defaults' : `${changed} ${changed === 1 ? 'change' : 'changes'} from default`}
          </a>
        {/if}
        {#each [['light', 'Open in Light'], ['timing', 'Open in Timing']] as const as [page, text] (page)}
          <a
            class={buttonVariants({ variant: 'outline', size: 'xs', class: 'shrink-0' })}
            href={selection.href(name, `${page}/${encodeURIComponent(profileId)}`)}>{text}</a
          >
        {/each}
      </div>
      <div class="text-sm text-fg-muted">
        {#if locked}
          {#if profile.desc}<p class={[READ, 'whitespace-pre-wrap']}>{profile.desc}</p>{/if}
        {:else}
          <TextArea
            size="inline"
            class="w-full"
            value={profile.desc}
            placeholder="Description"
            aria-label="Description"
            onChange={(text) => session?.updateProfile(profileId, { desc: text })}
          />
        {/if}
      </div>
    </div>

    <ProfileView {instrument} {profileId} shown={selection} />

    <Section heading="Tasks">
      {#if tasks.length > 0}
        <div class="flex flex-wrap gap-x-5 gap-y-1.5 frame-tinted px-3 py-2 text-sm">
          {#each tasks as task (task.id)}
            <a class="font-medium hover:underline" href={selection.href(name, `run/${encodeURIComponent(task.id)}`)}>
              {task.id}
            </a>
          {/each}
        </div>
      {:else}
        <p class="frame-tinted px-3 py-2 text-sm text-fg-muted">No task uses it</p>
      {/if}
    </Section>
  {/if}
</div>
