{{- define "hh.fullname" -}}hh-local{{- end -}}
{{- define "hh.runtimeServiceAccount" -}}{{ include "hh.fullname" . }}-runtime{{- end -}}
{{- define "hh.migrationServiceAccount" -}}{{ include "hh.fullname" . }}-migrator{{- end -}}
{{- define "hh.labels" -}}
app.kubernetes.io/name: hh-local
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
hh.local/target-cluster: {{ .Values.target.clusterId | quote }}
hh.local/target-namespace: {{ .Values.target.namespace | quote }}
hh.local/milestone: {{ .Values.target.milestone | quote }}
{{- end -}}
{{- define "hh.image" -}}
{{- $ref := printf "%s:%s" .Values.image.repository .Values.image.tag -}}
{{- if .Values.image.digest -}}{{ $ref = printf "%s@%s" $ref .Values.image.digest }}{{- end -}}
{{- $ref -}}
{{- end -}}
{{- define "hh.frontendImage" -}}
{{- $ref := printf "%s:%s" .Values.frontend.repository .Values.frontend.tag -}}
{{- if .Values.frontend.digest -}}{{ $ref = printf "%s@%s" $ref .Values.frontend.digest }}{{- end -}}
{{- $ref -}}
{{- end -}}
