import type { Api } from '$lib/api/client';
import { Topics } from '$lib/api/feed/topics.svelte';
import type { Acquisition, InstrumentInspection } from '$lib/api/generated';

import { Instrument } from './instrument.svelte';
import { InstrumentSession } from './session.svelte';
import { SpimInstrument, SpimSession } from './spim.svelte';

/** Keep the session paired with the instrument subtype it controls. */
function kind<I extends Instrument>(
  Model: new (name: string, topics: Topics) => I,
  Session: new (api: Api, topics: Topics, stationId: string, id: string, instrument: I) => InstrumentSession<I>
) {
  return {
    Model,
    session(api: Api, topics: Topics, stationId: string, id: string, name: string) {
      return new Session(api, topics, stationId, id, new Model(name, topics));
    }
  };
}

const plain = kind(Instrument, InstrumentSession);
const kinds = new Map([['vxl_spim.Microscope', kind(SpimInstrument, SpimSession)]]);

export function instrumentKind(target: string | undefined) {
  return kinds.get(target ?? '') ?? plain;
}

/** An inspected rig or a saved acquisition can be read without opening a live session. */
function instrumentOf(name: string, config: object, state: unknown, defaults: unknown): Instrument {
  const target = 'target' in config && typeof config.target === 'string' ? config.target : undefined;
  const { Model } = instrumentKind(target);
  return new Model(name, Topics.of({ config, state, default_state: defaults }));
}

export function inspectedInstrument(name: string, { files, problems }: InstrumentInspection): Instrument | null {
  const config = files.rig.model;
  if (!config || typeof config !== 'object') return null;
  // Only a missing state starts from defaults. A failed read must not look like a saved copy of them.
  const missing = files.state.data === null && !problems.some((problem) => problem.loc[0] === 'state');
  const state = missing ? files.default.model : files.state.model;
  return instrumentOf(name, config, state ?? {}, files.default.model ?? {});
}

export function recordedInstrument({ instrument_config, instrument_state }: Acquisition): Instrument {
  return instrumentOf(String(instrument_config.id), instrument_config, instrument_state, {});
}
