param(
    [Parameter(Mandatory = $true)][string]$Url,
    [Parameter(Mandatory = $true)][int]$MaxBytes
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$request = [System.Net.HttpWebRequest][System.Net.WebRequest]::Create($Url)
$request.AllowAutoRedirect = $false
$request.Timeout = 15000
$request.ReadWriteTimeout = 15000
$request.UserAgent = 'PresentationParser/1.0'
$request.AutomaticDecompression = [System.Net.DecompressionMethods]::GZip -bor [System.Net.DecompressionMethods]::Deflate

try {
    $response = $request.GetResponse()
} catch [System.Net.WebException] {
    if ($_.Exception.Status -eq [System.Net.WebExceptionStatus]::Timeout) { exit 124 }
    if ($null -eq $_.Exception.Response) { throw }
    $response = $_.Exception.Response
}
try {
    $status = [int]$response.StatusCode
    $metadata = @{
        status = $status
        content_type = [string]$response.ContentType
        location = [string]$response.Headers['Location']
        retry_after = [string]$response.Headers['Retry-After']
    } | ConvertTo-Json -Compress
    [Console]::WriteLine($metadata)
    if ($status -ge 200 -and $status -lt 300) {
        $stream = $response.GetResponseStream()
        $output = [Console]::OpenStandardOutput()
        $buffer = [byte[]]::new(65536)
        $total = 0
        while (($read = $stream.Read($buffer, 0, $buffer.Length)) -gt 0) {
            $total += $read
            if ($total -gt $MaxBytes) { throw 'Response exceeded size limit.' }
            $output.Write($buffer, 0, $read)
        }
    }
} finally {
    $response.Dispose()
}
