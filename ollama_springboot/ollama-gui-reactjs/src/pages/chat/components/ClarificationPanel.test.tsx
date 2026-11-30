import '@testing-library/jest-dom'
import { act, fireEvent, render, screen } from '@testing-library/react'
import ClarificationPanel from './ClarificationPanel'

test('an execution clarification requires an answer and prevents competing actions while submitting', async () => {
  let finish!: () => void
  const pending = new Promise<void>(resolve => { finish = resolve })
  const submit = jest.fn(() => pending)
  const cancel = jest.fn()
  render(<ClarificationPanel
    busy={false}
    clarification={{ clarification_id: 'platform', kind: 'execution', prompt: 'Which platform?' }}
    language='en'
    onCancel={cancel}
    onSubmit={submit}
  />)
  const answer = screen.getByRole('textbox', { name: 'Additional details' })
  const send = screen.getByRole('button', { name: 'Continue with details' })
  const cancelButton = screen.getByRole('button', { name: 'Cancel this task' })

  fireEvent.change(answer, { target: { value: '   ' } })
  expect(send).toBeDisabled()
  fireEvent.click(send)
  expect(submit).not.toHaveBeenCalled()

  fireEvent.change(answer, { target: { value: 'Linux' } })
  fireEvent.click(send)
  expect(submit).toHaveBeenCalledWith('Linux', undefined)
  expect(answer).toBeDisabled()
  expect(send).toBeDisabled()
  expect(cancelButton).toBeDisabled()
  fireEvent.click(send)
  fireEvent.click(cancelButton)
  expect(submit).toHaveBeenCalledTimes(1)
  expect(cancel).not.toHaveBeenCalled()

  await act(async () => {
    finish()
    await pending
  })
  expect(answer).toBeEnabled()
  expect(send).toBeEnabled()
  await act(async () => { fireEvent.click(cancelButton) })
  expect(cancel).toHaveBeenCalledTimes(1)
})

test('a pending cancellation disables clarification actions and preserves the draft if the form stays open', async () => {
  let finish!: () => void
  const pending = new Promise<void>(resolve => { finish = resolve })
  const cancel = jest.fn(() => pending)
  const submit = jest.fn()
  render(<ClarificationPanel
    busy={false}
    clarification={{ clarification_id: 'platform', kind: 'execution', prompt: 'Which platform?' }}
    language='en'
    onCancel={cancel}
    onSubmit={submit}
  />)
  const answer = screen.getByRole('textbox', { name: 'Additional details' })
  const send = screen.getByRole('button', { name: 'Continue with details' })
  const cancelButton = screen.getByRole('button', { name: 'Cancel this task' })
  fireEvent.change(answer, { target: { value: 'Linux' } })
  fireEvent.click(cancelButton)
  expect(cancelButton).toBeDisabled()
  expect(answer).toBeDisabled()
  expect(send).toBeDisabled()
  fireEvent.click(cancelButton)
  fireEvent.click(send)
  expect(cancel).toHaveBeenCalledTimes(1)
  expect(submit).not.toHaveBeenCalled()

  await act(async () => { finish(); await pending })
  expect(cancelButton).toBeEnabled()
  expect(answer).toHaveValue('Linux')
  await act(async () => { fireEvent.click(send) })
  expect(submit).toHaveBeenCalledWith('Linux', undefined)
})
