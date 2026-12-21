import { useEffect, useState } from 'react'
import { ActionIcon, Alert, Button, Center, Code, CopyButton, Group, Loader, Paper, Stack, Text, Title, Tooltip } from '@mantine/core'
import { IconAlertCircle, IconCheck, IconCopy, IconKey } from '@tabler/icons-react'
import axios from 'axios'

// Opened from the link in a reset email, by someone who is not signed in.
// Looking at the page changes nothing: the new access code is only made when
// the button is pressed, so a mail scanner that opens the link does not use it up.
export default function ResetAccess() {
  const token = window.location.pathname.split('/').filter(Boolean)[1] || ''
  const [checking, setChecking] = useState(true)
  const [email, setEmail] = useState('')
  const [error, setError] = useState('')
  const [working, setWorking] = useState(false)
  const [accessCode, setAccessCode] = useState('')

  useEffect(() => {
    axios
      .get(`/api/auth/reset/${encodeURIComponent(token)}`)
      .then((response) => setEmail(response.data.email))
      .catch((err) => setError(err.response?.data?.error || 'This link is no longer valid. Ask an administrator for a new one.'))
      .finally(() => setChecking(false))
  }, [token])

  const createCode = async () => {
    setWorking(true)
    try {
      const response = await axios.post(`/api/auth/reset/${encodeURIComponent(token)}`)
      setAccessCode(response.data.access_code)
    } catch (err: unknown) {
      const e = err as { response?: { data?: { error?: string } } }
      setError(e.response?.data?.error || 'The new access code could not be created. Please try again.')
    } finally {
      setWorking(false)
    }
  }

  return (
    <Center style={{ minHeight: '100vh', padding: 16 }}>
      <Paper shadow="md" p="xl" withBorder style={{ width: '100%', maxWidth: 460 }}>
        <Stack>
          <Group gap="xs">
            <IconKey size={22} />
            <Title order={3}>New access code</Title>
          </Group>

          {checking ? (
            <Center py="lg"><Loader /></Center>
          ) : accessCode ? (
            <>
              <Alert icon={<IconCheck size={16} />} color="green" title="Your new access code is ready">
                Copy it and keep it somewhere safe. It is shown only this once, and your old access code no longer works.
              </Alert>
              <Text size="sm" fw={500}>Access code for {email}</Text>
              <Group wrap="nowrap">
                <Code style={{ flex: 1, padding: 10, fontSize: 14, wordBreak: 'break-all' }}>{accessCode}</Code>
                <CopyButton value={accessCode}>
                  {({ copied, copy }) => (
                    <Tooltip label={copied ? 'Copied' : 'Copy'}>
                      <ActionIcon color={copied ? 'green' : 'blue'} onClick={copy} size="lg" aria-label="Copy access code">
                        {copied ? <IconCheck size={16} /> : <IconCopy size={16} />}
                      </ActionIcon>
                    </Tooltip>
                  )}
                </CopyButton>
              </Group>
              <Button component="a" href="/" mt="sm">Go to sign in</Button>
            </>
          ) : error ? (
            <>
              <Alert icon={<IconAlertCircle size={16} />} color="red">{error}</Alert>
              <Button component="a" href="/" variant="light">Go to sign in</Button>
            </>
          ) : (
            <>
              <Text size="sm">
                This creates a new access code for <strong>{email}</strong>. Your current access code stops working as soon as the new one is made.
              </Text>
              <Button onClick={createCode} loading={working} leftSection={<IconKey size={16} />}>
                Create my new access code
              </Button>
            </>
          )}
        </Stack>
      </Paper>
    </Center>
  )
}
