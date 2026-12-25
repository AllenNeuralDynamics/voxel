<script lang="ts">
  import { page } from '$app/state';
  import ProfileView from '$lib/ui/profiles/ProfileView.svelte';
  import { buttonVariants } from '@voxel/kit';

  import { useRun } from '../../../run.svelte';
  const shown = useRun();
  const profileId = $derived(page.params.profileId ?? '');
  const profile = $derived(shown.acquisition.profiles.get(profileId));
  $effect(() => {
    // An old direct link can point to a missing profile.
    if (!profile) void shown.visit('snapshot', true);
  });
</script>

{#if profile}
  <div class="saved-profile grid grid-cols-1 content-start gap-6 @min-[56rem]/snapshot:grid-cols-2">
    <ProfileView instrument={shown.acquisition.instrument} {profileId} shown="run">
      {#snippet spectrumAction()}
        {#if profile.volumes.length}
          <a class="text-sm text-accent-fg hover:underline" href={shown.href('data', '#volume-' + profile.volumes[0])}>
            Volume {profile.volumes[0]} in Data
          </a>
        {:else}
          <span class="text-sm text-fg-muted">Unused profile</span>
        {/if}
      {/snippet}
    </ProfileView>
    {#if profile.volumes.length > 1}
      <section class="col-span-full">
        <h3 class="mb-2 font-medium wrap-anywhere">Planned volumes using {shown.profileLabel(profileId)}</h3>
        <ul class="flex flex-wrap gap-1">
          {#each profile.volumes as v (v)}
            <li>
              <a
                class={buttonVariants({ variant: 'secondary', size: 'sm' })}
                href={shown.href('data', '#volume-' + v)}
                aria-label={v + ', show volume in Data'}>{v}</a
              >
            </li>
          {/each}
        </ul>
      </section>
    {/if}
  </div>
{/if}

<style>
  .saved-profile :global(section > header > h2) {
    font-size: var(--text-base);
    font-weight: 500;
    color: var(--fg);
  }
  /* Keep wide read-only tables, especially the sensor ROI, inside their own section. */
  .saved-profile :global(.frame-tinted) {
    overflow-x: auto;
  }
  @container snapshot (width < 26rem) {
    .saved-profile :global(.table-lined :is(td, th)) {
      padding-inline: 0.5rem;
    }
  }

  /* The spectrum axis shares its row with variable-width channel names. Keep
     the two endpoints and 100 nm intervals when 50 nm labels would collide. */
  .saved-profile :global(.frame-tinted > div[aria-hidden='true']:has(> span.absolute)) {
    container: spectrum / inline-size;
  }
  @container spectrum (width < 25rem) {
    .saved-profile :global(span.absolute:not(:first-child, :nth-child(3), :nth-child(5), :last-child)) {
      display: none;
    }
  }
  @container spectrum (width < 12rem) {
    .saved-profile :global(span.absolute:not(:first-child, :last-child)) {
      display: none;
    }
  }
</style>
