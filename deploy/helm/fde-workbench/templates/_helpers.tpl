{{- define "fde-workbench.name" -}}
{{- .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "fde-workbench.fullname" -}}
{{- printf "%s-%s" .Release.Name (include "fde-workbench.name" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "fde-workbench.labels" -}}
app.kubernetes.io/name: {{ include "fde-workbench.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}
