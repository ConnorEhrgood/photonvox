import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ImportRow } from '../api/types'
import type { Around } from '../lib/people'
import { PeopleButton, PeopleTable, usePeople } from './PeopleTable'

const SITE = (id: string, name: string) => ({ id, slug: id, name, address: '', timezone: 'America/New_York' })
const NEW: Around = { draft: { version: 1 }, site: 's1', sites: [SITE('s1', 'Main office')], numbers: null }
const THERE: Around = { site: 's1', sites: [SITE('s1', 'Main office'), SITE('s2', 'Annex')], numbers: ['+17245550124'],
  draft: { version: 1, users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100', email: 'ada@example.com' } } } }

/** A dialog's worth of page around the table: a button after it, and what it would send. `answer`: rows the API refuses. */
function Host({ around = NEW, max = 200, busy = false, onSend = () => {}, answer }: { around?: Around; max?: number; busy?: boolean; onSend?: (text: string) => void; answer?: Pick<ImportRow, 'errors' | 'problems'>[] }) {
  const people = usePeople('k', around, max)
  const send = () => { const { text, ids } = people.text(); onSend(text); if (answer) people.refuse(answer, ids) }
  return <><PeopleTable people={people} busy={busy} /><button>Back</button><PeopleButton people={people} busy={busy} words={(n) => `Add ${n}`} onSend={send} /></>
}
const field = (name: string, row: number) => screen.getByLabelText(`${name}, row ${row}`)
const rows = () => screen.getAllByRole('rowheader').length
const paste = (el: HTMLElement, text: string) => fireEvent.paste(el, { clipboardData: { getData: () => text } })

describe('typing people in', () => {
  it('by keyboard alone: Tab along the row, Enter for the next person, and a new row under the last', async () => {
    const onSend = vi.fn()
    render(<Host onSend={onSend} />)
    expect(rows()).toBe(3)
    expect(field('Name', 1)).toHaveFocus()                                          // the step before is gone, and the keyboard with it
    await userEvent.keyboard('Ada Front{Tab}')
    expect(field('Extension', 1)).toHaveValue('100')
    await userEvent.keyboard('{Tab}ada@example.com{Enter}Ben{Enter}Cora{Enter}')
    expect(field('Name', 4)).toHaveFocus()
    expect(field('Extension', 4)).toHaveValue('103')
    await userEvent.keyboard('{Enter}')                                             // nobody in the last row: no more rows
    expect(rows()).toBe(4)
    await userEvent.keyboard('Dev{Tab}{Tab}{Tab}')                                    // Tab in the last field
    expect(field('Name', 5)).toHaveFocus()
    await userEvent.keyboard('{Tab}{Tab}{Tab}')                                      // and out of an empty last row, never a trap
    expect(screen.getByRole('button', { name: 'Remove row 5' })).toHaveFocus()
    await userEvent.keyboard('{Tab}{Tab}{Tab}{Tab}{Enter}')
    expect(onSend).toHaveBeenCalledWith('name,extension,email,direct_number,site\nAda Front,100,ada@example.com,,\nBen,101,,,\nCora,102,,,\nDev,103,,,')
  })

  it('checks a field once the person leaves it, and clears the message as soon as it is right', async () => {
    render(<Host />)
    await userEvent.type(field('Name', 1), 'Ada')
    await userEvent.type(field('Email', 1), 'ada@example')
    expect(field('Email', 1)).not.toHaveAttribute('aria-invalid')
    await userEvent.tab()
    expect(field('Email', 1)).toBeInvalid()
    expect(field('Email', 1)).toHaveAccessibleDescription('That doesn’t look like an email address.')
    expect(screen.getByText('Row 1, email: That doesn’t look like an email address.')).toHaveAttribute('role', 'status')
    await userEvent.type(field('Email', 1), '.c')
    expect(field('Email', 1)).toBeValid()
    expect(screen.queryByText(/doesn’t look like/)).toBeNull()
    await userEvent.type(field('Email', 1), ',')                                    // wrong again: it waits again
    expect(field('Email', 1)).toBeValid()
  })

  it('or when they stop typing in it', async () => {
    render(<Host />)
    await userEvent.type(field('Extension', 1), '{Control>}a{/Control}911')
    expect(screen.queryByText(/is kept for emergency/)).toBeNull()
    expect(await screen.findByText('911 is kept for emergency and service calls.', undefined, { timeout: 2000 })).toBeInTheDocument()
    expect(screen.queryByText('Enter a name.')).toBeNull()                          // they are still in the row
    await userEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(await screen.findByText('Enter a name.')).toBeInTheDocument()
  })

  it('takes digits only in an extension, and gives one that is emptied the next free number again', async () => {
    render(<Host />)
    await userEvent.clear(field('Extension', 1))
    await userEvent.type(field('Extension', 1), '2x0y5')
    expect(field('Extension', 1)).toHaveValue('205')
    expect(field('Extension', 2)).toHaveValue('206')
    await userEvent.clear(field('Extension', 1))
    expect(field('Extension', 1)).toHaveValue('')
    await userEvent.tab()
    expect(field('Extension', 1)).toHaveValue('100')
  })

  it('tells both rows when they have the same extension, only once the second is typed', async () => {
    render(<Host around={THERE} />)
    await userEvent.type(field('Name', 1), 'Bo')
    await userEvent.clear(field('Extension', 1))
    await userEvent.type(field('Extension', 1), '201')
    await userEvent.type(field('Name', 2), 'Cy')
    await userEvent.clear(field('Extension', 2))
    await userEvent.type(field('Extension', 2), '201')
    expect(screen.queryByText(/already has 201/)).toBeNull()
    await userEvent.tab()
    expect(screen.getByText('Row 1 (Bo) already has 201.')).toBeInTheDocument()
    expect(screen.getByText('Row 2 (Cy) already has 201.')).toBeInTheDocument()
    expect(screen.getByText('2 rows need attention.')).toBeInTheDocument()            // said aloud as a number, not twice
    await userEvent.type(field('Extension', 1), '5')
    expect(screen.queryByText(/already has 201/)).toBeNull()
  })

  it('a click that leaves a field is over before the field speaks up, so the button does not move away from it', async () => {
    render(<Host />)
    await userEvent.type(field('Email', 1), 'x')
    const user = userEvent.setup()
    await user.pointer({ keys: '[MouseLeft>]', target: screen.getByRole('button', { name: 'Back' }) })
    expect(field('Email', 1)).not.toHaveFocus()
    expect(field('Email', 1)).toBeValid()
    await user.pointer({ keys: '[/MouseLeft]' })
    await waitFor(() => expect(field('Email', 1)).toBeInvalid())
  })

  it('offers a site and a direct number only where there is a choice', async () => {
    const onSend = vi.fn()
    const { unmount } = render(<Host around={THERE} onSend={onSend} />)
    await userEvent.type(field('Name', 1), 'Bo')
    expect(field('Site', 1)).toHaveValue('s1')
    await userEvent.selectOptions(field('Site', 1), 'Annex')
    await userEvent.selectOptions(field('Direct number', 1), '(724) 555-0124')
    await userEvent.click(screen.getByRole('button', { name: 'Add 1' }))
    expect(onSend).toHaveBeenCalledWith(expect.stringContaining('\nBo,101,,+17245550124,s2'))
    unmount()
    sessionStorage.clear()
    render(<Host />)
    expect(screen.queryByLabelText('Site, row 1')).toBeNull()
    expect(screen.queryByLabelText('Direct number, row 1')).toBeNull()
  })
})

describe('the main button', () => {
  it('says how many rows need attention and goes to the first; nothing is sent until they are right', async () => {
    const onSend = vi.fn()
    render(<Host onSend={onSend} />)
    paste(field('Name', 1), 'Ada\t100\nBen\t911\n\t102\tcy@example')
    const button = screen.getByRole('button', { name: 'Fix 2 rows that need attention' })
    await userEvent.click(button)
    expect(field('Extension', 2)).toHaveFocus()
    await userEvent.keyboard('101')
    expect(button).toHaveTextContent('Fix 1 row that needs attention')
    await userEvent.click(button)
    expect(field('Name', 3)).toHaveFocus()
    await userEvent.keyboard('Cy')
    await userEvent.type(field('Email', 3), '.com')
    expect(button).toHaveTextContent('Add 3')
    expect(onSend).not.toHaveBeenCalled()
    await userEvent.click(button)
    expect(onSend).toHaveBeenCalledTimes(1)
  })

  it('asks for somebody when the table is empty', async () => {
    const onSend = vi.fn()
    render(<Host onSend={onSend} />)
    await userEvent.click(screen.getByRole('button', { name: 'Add 0' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Add at least one person.')
    expect(field('Name', 1)).toHaveFocus()
    expect(onSend).not.toHaveBeenCalled()
    await userEvent.keyboard('A')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('shows what the API refused beside its field, until that is changed', async () => {
    const onSend = vi.fn()
    render(<Host around={THERE} onSend={onSend} answer={[{ problems: [], errors: [] }, { problems: ['x', 'y'], errors: [{ field: 'extension', message: 'extension 201 is taken' }, { field: 'email', message: 'no such address' }] }]} />)
    paste(field('Name', 1), 'Bo\t200\tbo@example.com\n\nCy\t201\tada@example.com')
    expect(field('Email', 2)).toHaveAccessibleDescription('Ada Front has this email too. That’s fine if they share it.')
    await userEvent.click(screen.getByRole('button', { name: 'Add 2' }))
    expect(screen.getByText('Extension 201 is taken.')).toBeInTheDocument()
    expect(screen.getByText('No such address.')).toBeInTheDocument()                 // the refusal, over the note that was there
    expect(field('Extension', 2)).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Fix 1 row that needs attention' })).toBeInTheDocument()
    await userEvent.type(field('Email', 2), 'x')
    expect(screen.queryByText('No such address.')).toBeNull()
    expect(screen.queryByText('Extension 201 is taken.')).toBeNull()                 // may be right now: the API says so again if not
    expect(screen.getByRole('button', { name: 'Add 2' })).toBeInTheDocument()
  })
})

describe('while the people are being sent', () => {
  it('nothing can be typed, for it would not be among them; what the API then refused is ready to be put right', () => {
    const { rerender } = render(<Host />)
    paste(field('Name', 1), 'Ada\nBen\t911')
    rerender(<Host busy />)
    expect(field('Name', 3)).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Add a person' })).toBeDisabled()
    rerender(<Host />)
    expect(field('Name', 3)).toBeEnabled()
  })

  it('keep the extensions they were sent with: after a reload they are never added a second time with the next ones', async () => {
    const { unmount } = render(<Host />)
    await userEvent.type(field('Name', 1), 'Bo')
    await userEvent.click(screen.getByRole('button', { name: 'Add 1' }))                                     // saved, and the answer lost
    unmount()
    render(<Host around={{ ...THERE, draft: { version: 1, users: { 'u-bo': { name: 'Bo', site: 's1', extension: '100' } } } }} />)
    expect(field('Extension', 1)).toHaveValue('100')
    expect(screen.getByText('Bo is in the phone system already, with 100. Remove this row.')).toBeInTheDocument()
    expect(field('Extension', 2)).toHaveValue('101')
  })
})

describe('rows', () => {
  it('are removed and brought back, with the keyboard near where it was', async () => {
    render(<Host />)
    paste(field('Name', 1), 'Ada\nBen\nCora')
    await userEvent.click(screen.getByRole('button', { name: 'Remove Ben' }))
    expect(screen.getByText('Ben removed.')).toHaveAttribute('role', 'status')
    expect(screen.getByRole('button', { name: 'Remove Cora' })).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByText('Cora removed.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(field('Name', 2)).toHaveValue('Cora')
    await userEvent.type(field('Name', 2), ' B')                                    // work on another row does not take the chance away
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect([1, 2, 3].map((n) => (field('Name', n) as HTMLInputElement).value)).toEqual(['Ada', 'Ben', 'Cora B'])
    expect([1, 2, 3].map((n) => (field('Extension', n) as HTMLInputElement).value)).toEqual(['100', '101', '102'])
    expect(screen.getByText('Ben is back.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
  })

  it('never run out, and an empty one goes without a word', async () => {
    render(<Host />)
    await userEvent.click(screen.getByRole('button', { name: 'Remove row 3' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove row 2' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove row 1' }))
    expect(rows()).toBe(1)
    expect(field('Name', 1)).toHaveFocus()
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
    await userEvent.type(field('Email', 1), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Remove row 1' }))
    expect(screen.getByText('Row 1 removed.')).toBeInTheDocument()
  })

  it('are cleared together, and that can be undone', async () => {
    render(<Host />)
    paste(field('Name', 1), 'Ada\nBen')
    await userEvent.click(screen.getByRole('button', { name: 'Clear the table' }))
    expect(screen.getByText('2 people removed.')).toBeInTheDocument()
    expect(field('Name', 1)).toHaveValue('')
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(field('Name', 2)).toHaveValue('Ben')
    expect(screen.getByText('That was undone.')).toBeInTheDocument()
  })

  it('stop at what the table holds', async () => {
    render(<Host max={4} />)
    await userEvent.click(screen.getByRole('button', { name: 'Add a person' }))
    expect(field('Name', 4)).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Add a person' })).toBeDisabled()
    await userEvent.keyboard('Di{Enter}')
    expect(rows()).toBe(4)
  })

  it('a phone starts with one, as each is a whole card there', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    render(<Host />)
    expect(rows()).toBe(1)
  })
})

describe('pasting', () => {
  it('fills rows and columns, says what it did not use, and is taken back whole until something is typed', async () => {
    render(<Host max={5} />)
    await userEvent.type(field('Name', 1), 'Ada')
    paste(field('Name', 2), 'Name\tDID\tTeam\tE-mail\nBen\t7245550123\tA\tben@example.com\nCora\t\tB\tcora@\nDi\nEd\nFlo\n')
    expect(screen.getByText('4 rows pasted. Not used: DID, Team. Give people their direct numbers under Users, once the phone system is set up.')).toBeInTheDocument()
    expect(field('Email', 2)).toHaveValue('ben@example.com')
    expect(field('Extension', 3)).toHaveValue('102')
    expect(field('Email', 3)).toBeInvalid()                                         // checked at once
    expect(screen.getByText(/^The last row you pasted is not in the table: it holds 5\./)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(screen.queryByText(/you pasted/)).toBeNull()
    expect(field('Name', 1)).toHaveValue('Ada')
    expect(field('Name', 2)).toHaveValue('')
    paste(field('Name', 2), 'Ben\nCora')
    await userEvent.type(field('Name', 1), 'x')
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
    expect(screen.queryByText('2 rows pasted.')).toBeNull()
  })

  it('goes on saying how many rows did not fit, whatever is typed, removed or cleared and brought back', async () => {
    render(<Host max={3} />)
    paste(field('Name', 1), 'Ada\nBen\nCora\nDi\nEd')
    const said = () => screen.queryByText('The last 2 rows you pasted are not in the table: it holds 3. Add these first, then the rest under Users, Import users.')
    await userEvent.type(field('Name', 1), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Remove Ben' }))
    expect(said()).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Clear the table' }))
    expect(said()).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(said()).toBeInTheDocument()
    paste(field('Name', 1), 'Ada\nBen')
    expect(said()).toBeNull()
  })

  it('leaves one value to the browser, and says when only a heading was copied', () => {
    render(<Host />)
    expect(paste(field('Name', 1), 'Ada Front')).toBe(true)                          // not taken over
    expect(paste(field('Name', 1), 'Name\tExtension')).toBe(false)
    expect(screen.getByText('Only the column names were pasted. Copy the rows under them too.')).toBeInTheDocument()
  })

  it('brings a column that has to be put right into view', async () => {
    render(<Host around={{ ...THERE, sites: THERE.sites.slice(0, 1), numbers: [] }} />)
    expect(screen.queryByLabelText('Site, row 1')).toBeNull()
    paste(field('Name', 1), 'Bo\t\t\t555-0100\tWarehouse')
    expect(field('Site', 1)).toHaveDisplayValue('Warehouse')
    expect(field('Site', 1)).toHaveAccessibleDescription('There’s no site called “Warehouse”. Choose one.')
    expect(field('Direct number', 1)).toHaveDisplayValue('555-0100')
    await userEvent.selectOptions(field('Direct number', 1), 'Site’s number')
    await userEvent.selectOptions(field('Site', 1), 'Main office')
    expect(screen.queryByLabelText('Site, row 1')).toBeNull()
    expect(within(screen.getByRole('table')).queryAllByText(/no site|isn’t a number/)).toEqual([])
  })
})

describe('what was typed', () => {
  it('is there again after the dialog closes or the page reloads, checked; an empty table keeps nothing', async () => {
    const { unmount } = render(<Host />)
    paste(field('Name', 1), 'Ada\t\tada@example\nBen\t205')
    unmount()
    const again = render(<Host />)
    expect(field('Name', 2)).toHaveValue('Ben')
    expect(field('Extension', 1)).toHaveValue('100')
    expect(field('Email', 1)).toBeInvalid()
    await userEvent.clear(field('Extension', 2))
    await userEvent.type(field('Extension', 2), '100')
    expect(field('Extension', 1)).toHaveValue('101')                                // still a suggestion: it moves aside
    await userEvent.click(screen.getByRole('button', { name: 'Clear the table' }))
    expect(sessionStorage.getItem('k')).toBeNull()
    again.unmount()
    sessionStorage.setItem('k', '[{"name":"Old","email":7},null]')                  // whatever is there, the page opens
    render(<Host />)
    expect(field('Name', 1)).toHaveValue('Old')
    expect(field('Email', 1)).toHaveValue('7')
  })

  it('follows the phone system when it changes underneath', () => {
    const { rerender } = render(<Host />)
    rerender(<Host around={THERE} />)
    expect(field('Extension', 1)).toHaveValue('101')
    rerender(<Host around={{ ...THERE }} />)
    expect(field('Extension', 1)).toHaveValue('101')
  })
})
