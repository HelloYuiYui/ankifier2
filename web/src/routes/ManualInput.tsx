import { type ChangeEvent, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { api } from '../api/client'
import { Banner } from '../components/Banner'
import { ClozePreview } from '../components/ClozePreview'
import type {
	CardDraft,
	ClozeResult,
	HealthResponse,
	ManualDeck,
	ManualRowInput,
	AudioSide,
} from '../api/types'

import { emptyManualRow, useBatch } from '../store/batch'
import { manualRowsFromCsv } from '../lib/csv'
import { rowActions } from '../lib/rows'
import { useDebounced } from '../lib/useDebounced'
import { useHealth } from '../lib/useHealth'

/** Mirrors cloze.MARKER_RE: a front with a complete marker is a cloze card. */
const MARKER_RE = /\[\[.+?\]\]/
const hasMarker = (text: string) => MARKER_RE.test(text)

/** Rows persisted before this column existed have no side; they read the front. */
const sideOf = (row: ManualRowInput): AudioSide => row.audioSide ?? 'front'

const DECK_OPTIONS: { value: ManualDeck; label: string }[] = [
	{ value: 'vocabulary', label: 'Vocabulary' },
	{ value: 'grammar', label: 'Grammar' },
	{ value: 'bulgarian', label: 'Bulgarian' },
	{ value: 'arabic', label: 'Arabic' },
]

const SIDE_OPTIONS: { value: AudioSide; label: string }[] = [
	{ value: 'front', label: 'Front' },
	{ value: 'back', label: 'Back' },
]

const deckName = (value: ManualDeck, decks: HealthResponse['decks'] | null) =>
	({
		vocabulary: decks?.generated,
		grammar: decks?.asIs,
		bulgarian: decks?.bulgarian,
		arabic: decks?.arabic,
	})[value]

/**
 * The manual flow, in one screen.
 *
 * It used to be input -> POST /manual/run -> review, but building a manual card
 * is pure string work: nothing needed a round trip except the marker rendering
 * itself, and that is batched and debounced here. So the preview column *is*
 * the review step, and you see the finished card as you type it.
 */
export function ManualInput() {
	const navigate = useNavigate()
	const rows = useBatch((s) => s.manualRows)
	const setRows = useBatch((s) => s.setManualRows)
	const setDrafts = useBatch((s) => s.setDrafts)
	const deck = useBatch((s) => s.manualDeck)
	const setDeck = useBatch((s) => s.setManualDeck)
	const audioSide = useBatch((s) => s.manualAudioSide)
	const setAllSides = useBatch((s) => s.setManualAudioSide)

	const decks = useHealth().health?.decks ?? null

	const [previews, setPreviews] = useState<Record<string, ClozeResult>>({})
	const [error, setError] = useState<string | null>(null)
	const [notice, setNotice] = useState<string | null>(null)
	const fileInput = useRef<HTMLInputElement>(null)

	// One request for the whole table, not one per row.
	const clozeRows = useMemo(() => rows.filter((r) => hasMarker(r.front)), [rows])
	const debounced = useDebounced(
		useMemo(() => clozeRows.map((r) => ({ id: r.id, text: r.front })), [clozeRows]),
		150,
	)

	useEffect(() => {
		if (!debounced.length) return
		let cancelled = false
		const textOf = new Map(debounced.map((d) => [d.id, d.text]))

		api.clozePreview(debounced)
			.then(({ results }) => {
				if (cancelled) return
				// Cached by TEXT, not by row id. Keying by row would show the previous
				// render against text that has already changed; keyed by text, a stale
				// entry simply isn't found, and retyping something hits the cache.
				setPreviews((prev) => ({
					...prev,
					...Object.fromEntries(
						results.flatMap((r) => {
							const text = textOf.get(r.id)
							return text === undefined ? [] : [[text, r] as const]
						}),
					),
				}))
			})
			.catch(() => {
				/* a failed preview is cosmetic; the add path renders server-side anyway */
			})

		return () => {
			cancelled = true
		}
	}, [debounced])

	const {
		patch,
		add: addRow,
		remove: removeRow,
	} = rowActions(rows, setRows, () => emptyManualRow(audioSide))

	/** `source` names where the text came from: a file name or "the clipboard". */
	const importText = (text: string, source: string) => {
		const { rows: imported, skipped } = manualRowsFromCsv(text, () =>
			emptyManualRow(audioSide),
		)
		if (!imported.length) {
			setNotice(null)
			setError(`No rows with a front in ${source}.`)
			return
		}
		// Appended after the rows already typed, minus the blank ones.
		setRows([...rows.filter((r) => r.front.trim() || r.back.trim()), ...imported])
		setError(null)
		setNotice(
			`Imported ${imported.length} row${imported.length > 1 ? 's' : ''} from ${source}` +
				(skipped ? `, skipped ${skipped} without a front.` : '.'),
		)
	}

	const importCsv = async (e: ChangeEvent<HTMLInputElement>) => {
		const file = e.target.files?.[0]
		// Cleared so picking the same file again still fires onChange.
		e.target.value = ''
		if (!file) return
		importText(await file.text(), file.name)
	}

	const pasteCsv = async () => {
		let text: string
		try {
			text = await navigator.clipboard.readText()
		} catch {
			setNotice(null)
			setError(
				'Could not read the clipboard. Allow clipboard access and try again.',
			)
			return
		}
		importText(text, 'the clipboard')
	}

	const toReview = async () => {
		const filled = rows.filter((r) => r.front.trim())
		if (!filled.length) {
			setError('Add at least one card front.')
			return
		}

		// A marked row whose preview has not landed yet would otherwise go through
		// with its raw [[...]] text and become a Basic card.
		const rendered = { ...previews }
		const missing = filled.filter((r) => hasMarker(r.front) && !rendered[r.front])
		if (missing.length) {
			try {
				const { results } = await api.clozePreview(
					missing.map((r) => ({ id: r.id, text: r.front })),
				)
				const textOf = new Map(missing.map((r) => [r.id, r.front]))
				for (const result of results) {
					const text = textOf.get(result.id)
					if (text !== undefined) rendered[text] = result
				}
			} catch (e) {
				setError(`Could not render the cloze markers: ${String(e)}`)
				return
			}
		}

		const drafts: CardDraft[] = filled.map((r) => {
			// Rows without a marker are plain front/back cards.
			const preview = hasMarker(r.front) ? rendered[r.front] : undefined
			const plain = preview?.plain ?? r.front.trim()
			const cloze = preview?.cloze ?? r.front.trim()
			const audioSide = sideOf(r)

			return {
				id: `${r.id}#1`,
				sourceId: r.id,
				kind: 'manual',
				word: r.front.trim(),
				senseNumber: 1,
				senseDescription: '',
				sentence: plain,
				clozeSentence: cloze,
				translation: r.back.trim(),
				hiddenText: '',
				hint: '',
				level: null,
				...(deck === 'bulgarian' || deck === 'arabic'
					? { language: deck, deckTarget: null }
					: { language: 'french' as const, deckTarget: deck }),
				audioSide,
				// Names a front without markers; the server names a cloze after
				// its hidden text instead. A back-read row needs no stem: the
				// back names its own file.
				audioStem: audioSide === 'back' ? null : plain,
			}
		})

		setDrafts(drafts)
		void navigate('/review')
	}

	return (
		<div className="panel">
			<h2>Cards to write by hand</h2>
			<p className="intro">
				Nothing here touches the Mistral AI. Mark what to hide as{' '}
				<code>[[word]]</code>, or <code>[[word:hint]]</code> to show a hint on
				the card. A front without markers becomes a plain front/back card. A
				comma-separated CSV import (from a file or pasted from the clipboard)
				takes front, back and an optional audio column (<code>front</code> or{' '}
				<code>back</code>), by position or by a header naming them.
			</p>
			<p className="intro">
				<strong>Audio</strong> picks which side is read aloud — switch a row to{' '}
				<em>Back</em> when hearing the front would give the answer away, as it
				would for a conjugation you mean to produce from memory. The toggle
				above the table sets every row at once, and new rows follow it; a row's
				own dropdown still overrides it. The sound sits on the back of the card
				either way, so it only plays once you turn the card over.
			</p>

			<div className="controls">
				<div className="segmented" role="radiogroup" aria-label="Deck">
					{DECK_OPTIONS.map(({ value, label }) => (
						<button
							key={value}
							role="radio"
							aria-checked={deck === value}
							className={deck === value ? 'active' : undefined}
							onClick={() => setDeck(value)}
						>
							{deckName(value, decks) ?? label}
						</button>
					))}
				</div>

				{/* Neither is checked while the rows disagree. */}
				<div
					className="segmented"
					role="radiogroup"
					aria-label="Audio for all rows"
				>
					<span className="small muted">Read aloud</span>
					{SIDE_OPTIONS.map(({ value, label }) => {
						const all = rows.every((r) => sideOf(r) === value)
						return (
							<button
								key={value}
								role="radio"
								aria-checked={all}
								className={all ? 'active' : undefined}
								onClick={() => setAllSides(value)}
							>
								{label}
							</button>
						)
					})}
				</div>
			</div>

			<div className="scroll">
				<table className="manual-table">
					<thead>
						<tr>
							<th className="front">Front</th>
							<th className="back">Back</th>
							<th>Audio</th>
							<th />
						</tr>
					</thead>
					<tbody>
						{rows.map((row) => {
							const marked = hasMarker(row.front)
							const preview = marked ? previews[row.front] : undefined
							return (
								<tr key={row.id}>
									<td>
										<textarea
											rows={1}
											value={row.front}
											placeholder="Il faut que tu [[sois:être]] là"
											onChange={(e) =>
												patch(row.id, { front: e.target.value })
											}
										/>
										{marked && (
											<div className="preview">
												{preview ? (
													<ClozePreview
														cloze={preview.cloze}
													/>
												) : (
													<span className="muted">…</span>
												)}
											</div>
										)}
									</td>
									<td>
										<textarea
											rows={1}
											value={row.back}
											placeholder="You have to be there"
											onChange={(e) =>
												patch(row.id, { back: e.target.value })
											}
										/>
									</td>
									<td>
										<select
											aria-label="Audio from"
											value={sideOf(row)}
											onChange={(e) =>
												patch(row.id, {
													audioSide: e.target
														.value as AudioSide,
												})
											}
										>
											<option value="front">Front</option>
											<option value="back">Back</option>
										</select>
										{sideOf(row) === 'back' && !row.back.trim() && (
											<div className="small muted">
												No back text — no audio.
											</div>
										)}
									</td>
									<td>
										<button
											className="icon"
											onClick={() => removeRow(row.id)}
											aria-label="Remove row"
										>
											✕
										</button>
									</td>
								</tr>
							)
						})}
					</tbody>
				</table>
			</div>

			{error && <Banner tone="error">{error}</Banner>}
			{notice && !error && <Banner tone="ok">{notice}</Banner>}

			<div className="actions">
				<button onClick={addRow}>Add row</button>
				<button onClick={() => fileInput.current?.click()}>Import CSV</button>
				<button onClick={() => void pasteCsv()}>Paste CSV</button>
				<input
					ref={fileInput}
					type="file"
					accept=".csv,.txt,text/csv"
					aria-label="CSV file"
					hidden
					onChange={(e) => void importCsv(e)}
				/>
				<span className="spacer" />
				<button className="primary" onClick={() => void toReview()}>
					Review
				</button>
			</div>
		</div>
	)
}
