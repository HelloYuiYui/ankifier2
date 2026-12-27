import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { needsCloze } from '@ankifier/api'

import { api } from '../api/client'
import { ClozePreview } from '../components/ClozePreview'
import { EditableCell } from '../components/EditableCell'
import type { CardDraft } from '../api/types'
import { keptDrafts, useBatch } from '../store/batch'
import { useAsyncAction } from '../lib/useAsyncAction'
import { useDebounced } from '../lib/useDebounced'

/** The first field Anki compares for duplicates, whichever note type it is. */
const frontOf = (d: CardDraft) => `${d.clozeSentence}\u0000${d.sentence}`

/**
 * One review table for all three kinds.
 *
 * There were two near-identical templates for this, because generated and
 * manual cards arrived by different routes. They are the same shape of thing by
 * the time they get here -- add_one() has always treated them identically -- so
 * `kind` only decides which columns are worth showing.
 */
export function Review() {
	const navigate = useNavigate()
	const drafts = useBatch((s) => s.drafts)
	const keep = useBatch((s) => s.keep)
	const errors = useBatch((s) => s.errors)
	const source = useBatch((s) => s.source)
	const toggleKeep = useBatch((s) => s.toggleKeep)
	const setAllKeep = useBatch((s) => s.setAllKeep)
	const updateDraft = useBatch((s) => s.updateDraft)
	const setAllTags = useBatch((s) => s.setAllTags)
	const startAdding = useBatch((s) => s.startAdding)
	const setResults = useBatch((s) => s.setResults)
	const fail = useBatch((s) => s.fail)

	const { run, pending: busy, error, setError } = useAsyncAction<'dry' | 'real'>()

	const kept = keptDrafts({ drafts, keep })
	const showSenses = drafts.some((d) => d.kind === 'generated')
	const unclozed = kept.filter(needsCloze)

	// Id -> the front that was checked. A flag only counts while the front is
	// unchanged, so editing a duplicate clears it before the next check lands.
	const [duplicates, setDuplicates] = useState<Record<string, string>>({})
	const settled = useDebounced(drafts, 400)
	useEffect(() => {
		if (!settled.length) return
		let cancelled = false
		api.checkCards(settled)
			.then(({ duplicates: ids }) => {
				if (cancelled) return
				const byId = new Map(settled.map((d) => [d.id, d]))
				setDuplicates(
					Object.fromEntries(
						ids.flatMap((id) => {
							const d = byId.get(id)
							return d ? [[id, frontOf(d)] as const] : []
						}),
					),
				)
			})
			.catch(() => {
				/* cosmetic: the add skips duplicates itself */
			})
		return () => {
			cancelled = true
		}
	}, [settled])
	const isDuplicate = (d: CardDraft) => duplicates[d.id] === frontOf(d)
	const keptDuplicates = kept.filter(isDuplicate)

	const add = async (dryRun: boolean) => {
		if (!kept.length) {
			setError('Nothing is ticked.')
			return
		}
		if (unclozed.length) return
		startAdding()
		await run(
			async () => {
				const { results } = await api.addCards({ cards: kept, dryRun })
				setResults(results)
				void navigate('/results')
			},
			{ key: dryRun ? 'dry' : 'real', onError: fail },
		)
	}

	if (!drafts.length) {
		return (
			<div className="panel">
				<p className="empty">
					Nothing to review yet. Start from <Link to="/">Generate</Link> or{' '}
					<Link to="/manual">Manual</Link>.
				</p>
			</div>
		)
	}

	const edit = (id: string, field: keyof CardDraft) => (next: string) =>
		updateDraft(id, { [field]: next })

	return (
		<div className="panel">
			<h2>
				Review — {kept.length} of {drafts.length} selected
			</h2>
			<p className="small muted" style={{ marginTop: 0 }}>
				Click the spoken text, card front, back or tags to edit it. Tags are
				comma-separated and are added to the level and word-class tags. Editing
				the spoken text gives the card its own audio file — it never overwrites
				a card you have already made. A row marked{' '}
				<span className="badge neutral">reads the back</span> is spoken from its
				back text, so editing either edits both.
			</p>

			{errors.length > 0 && (
				<div className="banner warn">
					{errors.length} row{errors.length > 1 ? 's' : ''} produced nothing
					and cannot be added:
					{errors.map((e) => (
						<div key={e.sourceId} className="small">
							<strong>{e.text}</strong> — {e.message}
						</div>
					))}
				</div>
			)}

			{unclozed.length > 0 && (
				<div className="banner warn">
					{unclozed.length} card{unclozed.length > 1 ? 's have' : ' has'} no
					cloze because the hidden text was not found in the sentence. Mark it
					in the card front as <code>{'{{c1::text::hint}}'}</code>, or untick
					the card, before adding.
				</div>
			)}

			{keptDuplicates.length > 0 && (
				<div className="banner warn">
					{keptDuplicates.length} card
					{keptDuplicates.length > 1 ? 's are' : ' is'} already in Anki and
					will be skipped without generating audio. Edit the card front to
					make it a new card, or untick it.
				</div>
			)}

			<div className="scroll">
				<table>
					<thead>
						<tr>
							<th>Keep</th>
							<th>Word</th>
							{showSenses && <th>Sense</th>}
							<th style={{ width: '21%' }}>Spoken text</th>
							<th style={{ width: '26%' }}>Card front</th>
							<th style={{ width: '16%' }}>Back</th>
							<th style={{ width: '12%' }}>Tags</th>
							{showSenses && <th>Level</th>}
						</tr>
					</thead>
					<tbody>
						{drafts.map((d, i) => (
							<tr
								key={d.id}
								className={
									!keep[d.id]
										? 'dropped'
										: needsCloze(d)
											? 'needs-cloze'
											: undefined
								}
							>
								<td>
									<input
										type="checkbox"
										checked={!!keep[d.id]}
										onChange={() => toggleKeep(d.id)}
									/>
								</td>
								<td>
									<div>{d.word}</div>
									{d.kind !== 'generated' && (
										<span className="badge neutral">
											{d.kind === 'as_is' ? 'as is' : 'manual'}
										</span>
									)}
									{isDuplicate(d) && (
										<span className="badge skipped">
											already in Anki
										</span>
									)}
								</td>
								{showSenses && (
									<td className="small muted">
										{d.senseDescription || '—'}
									</td>
								)}
								<td>
									{/* Bound to whichever field is read aloud: a
									    column called "Spoken text" that showed the
									    front of a back-read card would be a lie,
									    and editing it would change nothing. */}
									<EditableCell
										label="Spoken text"
										value={
											d.audioSide === 'back'
												? d.translation
												: d.sentence
										}
										onChange={edit(
											d.id,
											d.audioSide === 'back'
												? 'translation'
												: 'sentence',
										)}
									/>
									{d.audioSide === 'back' && (
										<span className="badge neutral">
											reads the back
										</span>
									)}
								</td>
								<td>
									<EditableCell
										label="Card front"
										className="mono"
										value={d.clozeSentence}
										onChange={edit(d.id, 'clozeSentence')}
									/>
									<ClozePreview cloze={d.clozeSentence} />
									{needsCloze(d) && (
										<span className="badge skipped">no cloze</span>
									)}
								</td>
								<td>
									<EditableCell
										label="Back"
										value={d.translation}
										onChange={edit(d.id, 'translation')}
									/>
								</td>
								<td className="small">
									<EditableCell
										label="Tags"
										value={d.extraTags ?? ''}
										onChange={edit(d.id, 'extraTags')}
									/>
									{i === 0 &&
										drafts.length > 1 &&
										d.extraTags?.trim() && (
											<button
												type="button"
												className="icon"
												title="Replace every other card's tags with these"
												onClick={() =>
													setAllTags(d.extraTags ?? '')
												}
											>
												Copy to all ↓
											</button>
										)}
								</td>
								{showSenses && (
									<td className="small muted">
										{d.level ?? 'not returned'}
										{d.partOfSpeech && (
											<div>
												<span className="badge neutral">
													{d.partOfSpeech}
												</span>
											</div>
										)}
										{d.gender && (
											<div>
												<span className="badge neutral">
													{d.gender}
												</span>
											</div>
										)}
									</td>
								)}
							</tr>
						))}
					</tbody>
				</table>
			</div>

			{error && (
				<div className="banner error" style={{ marginTop: 14 }}>
					{error}
				</div>
			)}

			<div className="actions">
				<Link to={source === 'manual' ? '/manual' : '/'}>
					<button>Back</button>
				</Link>
				<button onClick={() => setAllKeep(kept.length !== drafts.length)}>
					{kept.length === drafts.length ? 'Untick all' : 'Tick all'}
				</button>
				<span className="spacer" />
				<button
					onClick={() => add(true)}
					disabled={busy !== null || unclozed.length > 0}
				>
					{busy === 'dry' && <span className="spinner" />}
					Dry run
				</button>
				<button
					className="primary"
					onClick={() => add(false)}
					disabled={busy !== null || unclozed.length > 0}
				>
					{busy === 'real' && <span className="spinner" />}
					{busy === 'real' ? 'Adding…' : `Add ${kept.length} to Anki`}
				</button>
			</div>

			<p className="hint-line">
				<strong>Dry run</strong> checks decks, filenames and note types without
				writing to Anki or spending ElevenLabs credits.
			</p>
		</div>
	)
}
