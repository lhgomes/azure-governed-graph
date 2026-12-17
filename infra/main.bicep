// Foundation only: no container workloads, agent versions or member-facing routes.
targetScope = 'subscription'
param environmentName string
param location string
param searchLocation string = location
param resourceGroupName string
param namingSeed string
param principalId string
param publisherEmail string
param deployDevIssuer bool = false
param deploySyntheticContactCentre bool = false
param deployAdminConsole bool = false
param deployVoicePersona bool = false
param counsellorModelName string = 'gpt-4.1'
param counsellorModelVersion string = '2025-04-14'
param compactModelName string = 'gpt-4.1-mini'
param compactModelVersion string = '2025-04-14'
param embeddingModelName string = 'text-embedding-3-large'
param embeddingModelVersion string = '1'
param decisionDeployment string = 'decision-v1'
param retainedSubnets array = []
@description('The gg-dev voice agent: a delegated subnet for hosted agents injected into the Foundry account at creation, a private endpoint to it, and a dedicated registry for the engine image.')
param deployVoiceAgent bool = false

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
  tags: { 'azd-env-name': environmentName, workload: 'gg-journey-graph', data: 'synthetic' }
}
var token = empty(namingSeed)
  ? toLower(uniqueString(subscription().id, rg.id, environmentName))
  : toLower(uniqueString(subscription().id, rg.id, environmentName, namingSeed))
var tags = { 'azd-env-name': environmentName, workload: 'gg-journey-graph', data: 'synthetic' }
module network 'modules/network.bicep' = {
  name: 'network'
  scope: rg
  params: { location: location, tags: tags, token: token, retainedSubnets: retainedSubnets, deployVoiceAgent: deployVoiceAgent }
}
module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  scope: rg
  params: { location: location, tags: tags, token: token }
}
module security 'modules/security.bicep' = {
  name: 'security'
  scope: rg
  params: {
    location: location
    tags: tags
    token: token
    deployDevIssuer: deployDevIssuer
    deploySyntheticContactCentre: deploySyntheticContactCentre
    deployAdminConsole: deployAdminConsole
    deployVoicePersona: deployVoicePersona
    privateEndpointSubnetId: network.outputs.privateEndpointSubnetId
    virtualNetworkId: network.outputs.virtualNetworkId
  }
}
module data 'modules/data.bicep' = {
  name: 'data'
  scope: rg
  params: {
    location: location
    searchLocation: searchLocation
    tags: tags
    token: token
    privateEndpointSubnetId: network.outputs.privateEndpointSubnetId
    virtualNetworkId: network.outputs.virtualNetworkId
    deploySyntheticContactCentre: deploySyntheticContactCentre
    deployAdminConsole: deployAdminConsole
  }
}
module ai 'modules/ai.bicep' = {
  name: 'ai'
  scope: rg
  params: {
    location: location
    tags: tags
    token: token
    counsellorModelName: counsellorModelName
    counsellorModelVersion: counsellorModelVersion
    compactModelName: compactModelName
    compactModelVersion: compactModelVersion
    embeddingModelName: embeddingModelName
    embeddingModelVersion: embeddingModelVersion
    decisionDeployment: decisionDeployment
    appInsightsId: monitoring.outputs.appInsightsId
    appInsightsRouting: monitoring.outputs.appInsightsRouting
    agentSubnetId: network.outputs.agentSubnetId
  }
}
module foundryPrivateEndpoint 'modules/foundry-private-endpoint.bicep' = if (deployVoiceAgent) {
  name: 'foundry-private-endpoint'
  scope: rg
  params: {
    location: location
    tags: tags
    token: token
    accountId: ai.outputs.aiServicesId
    privateEndpointSubnetId: network.outputs.privateEndpointSubnetId
    virtualNetworkId: network.outputs.virtualNetworkId
  }
}
module voiceEngineRegistry 'modules/voice-engine-registry.bicep' = if (deployVoiceAgent) {
  name: 'voice-engine-registry'
  scope: rg
  params: { location: location, tags: tags, token: token, projectPrincipalId: ai.outputs.projectPrincipalId }
}
module compute 'modules/compute-foundation.bicep' = {
  name: 'compute-foundation'
  scope: rg
  params: {
    location: location
    tags: tags
    token: token
    logAnalyticsId: monitoring.outputs.logAnalyticsId
    infrastructureSubnetId: network.outputs.infrastructureSubnetId
    privateEndpointSubnetId: network.outputs.privateEndpointSubnetId
    virtualNetworkId: network.outputs.virtualNetworkId
  }
}
module gateway 'modules/gateway-foundation.bicep' = {
  name: 'gateway-foundation'
  scope: rg
  params: {
    location: location
    tags: tags
    token: token
    publisherEmail: publisherEmail
    apimSubnetId: network.outputs.apimSubnetId
  }
}
module rbac 'modules/rbac.bicep' = {
  name: 'rbac'
  scope: rg
  params: {
    runtimePrincipalId: security.outputs.runtimePrincipalId
    pipelinePrincipalId: security.outputs.pipelinePrincipalId
    fairnessPrincipalId: security.outputs.fairnessPrincipalId
    developerPrincipalId: principalId
    keyVaultName: security.outputs.keyVaultName
    storageName: data.outputs.storageName
    contentStorageName: data.outputs.contentStorageName
    searchName: data.outputs.searchName
    searchPrincipalId: data.outputs.searchPrincipalId
    contentPublisherPrincipalId: security.outputs.contentPublisherPrincipalId
    registryName: compute.outputs.registryName
    aiServicesName: ai.outputs.aiServicesName
    foundryProjectName: last(split(ai.outputs.projectEndpoint, '/'))
    contentSafetyName: ai.outputs.contentSafetyName
    serviceBusName: data.outputs.serviceBusName
    strategyPrincipalId: security.outputs.strategyPrincipalId
    appInsightsName: last(split(monitoring.outputs.appInsightsId, '/'))
    deployDevIssuer: deployDevIssuer
    devIssuerPrincipalId: security.outputs.devIssuerPrincipalId
    deploySyntheticContactCentre: deploySyntheticContactCentre
    contactCentrePrincipalId: security.outputs.contactCentrePrincipalId
    deployAdminConsole: deployAdminConsole
    adminPrincipalId: security.outputs.adminPrincipalId
    gapReviewPrincipalId: security.outputs.gapReviewPrincipalId
  }
}
output foundation object = {
  token: token
  voiceEngine: deployVoiceAgent ? {
    registryName: voiceEngineRegistry!.outputs.registryName
    environmentDefaultDomain: compute.outputs.environmentDefaultDomain
  } : {}
  network: {
    virtualNetworkId: network.outputs.virtualNetworkId
    infrastructureSubnetId: network.outputs.infrastructureSubnetId
    apimSubnetId: network.outputs.apimSubnetId
    privateEndpointSubnetId: network.outputs.privateEndpointSubnetId
  }
  monitoring: {
    logAnalyticsId: monitoring.outputs.logAnalyticsId
    logAnalyticsName: monitoring.outputs.logAnalyticsName
    logAnalyticsCustomerId: monitoring.outputs.logAnalyticsCustomerId
    appInsightsId: monitoring.outputs.appInsightsId
    appInsightsRouting: monitoring.outputs.appInsightsRouting
  }
  security: {
    runtimeIdentityId: security.outputs.runtimeIdentityId
    runtimeIdentityClientId: security.outputs.runtimeIdentityClientId
    runtimePrincipalId: security.outputs.runtimePrincipalId
    memberValuesIdentityId: security.outputs.memberValuesIdentityId
    memberValuesClientId: security.outputs.memberValuesClientId
    memberValuesPrincipalId: security.outputs.memberValuesPrincipalId
    pipelineIdentityId: security.outputs.pipelineIdentityId
    pipelinePrincipalId: security.outputs.pipelinePrincipalId
    pipelineClientId: security.outputs.pipelineClientId
    fairnessIdentityId: security.outputs.fairnessIdentityId
    fairnessPrincipalId: security.outputs.fairnessPrincipalId
    fairnessClientId: security.outputs.fairnessClientId
    strategyIdentityId: security.outputs.strategyIdentityId
    strategyClientId: security.outputs.strategyClientId
    strategyPrincipalId: security.outputs.strategyPrincipalId
    contentPublisherIdentityId: security.outputs.contentPublisherIdentityId
    contentPublisherClientId: security.outputs.contentPublisherClientId
    contentPublisherPrincipalId: security.outputs.contentPublisherPrincipalId
    keyVaultName: security.outputs.keyVaultName
    keyVaultUri: security.outputs.keyVaultUri
    signingKeyName: security.outputs.signingKeyName
    devIssuerIdentityId: security.outputs.devIssuerIdentityId
    devIssuerPrincipalId: security.outputs.devIssuerPrincipalId
    devIssuerClientId: security.outputs.devIssuerClientId
    contactCentreIdentityId: security.outputs.contactCentreIdentityId
    contactCentreClientId: security.outputs.contactCentreClientId
    contactCentrePrincipalId: security.outputs.contactCentrePrincipalId
    adminIdentityId: security.outputs.adminIdentityId
    adminClientId: security.outputs.adminClientId
    adminPrincipalId: security.outputs.adminPrincipalId
    gapReviewIdentityId: security.outputs.gapReviewIdentityId
    gapReviewClientId: security.outputs.gapReviewClientId
    gapReviewPrincipalId: security.outputs.gapReviewPrincipalId
    personaIdentityId: security.outputs.personaIdentityId
    personaClientId: security.outputs.personaClientId
    personaPrincipalId: security.outputs.personaPrincipalId
  }
  data: {
    storageId: data.outputs.storageId
    storageName: data.outputs.storageName
    blobEndpoint: data.outputs.blobEndpoint
    contentStorageId: data.outputs.contentStorageId
    contentStorageName: data.outputs.contentStorageName
    contentBlobEndpoint: data.outputs.contentBlobEndpoint
    searchName: data.outputs.searchName
    searchEndpoint: data.outputs.searchEndpoint
    contentSharedLinkId: data.outputs.contentSharedLinkId
    serviceBusId: data.outputs.serviceBusId
    serviceBusFqdn: data.outputs.serviceBusFqdn
  }
  ai: {
    aiServicesName: ai.outputs.aiServicesName
    aiServicesEndpoint: ai.outputs.aiServicesEndpoint
    contentSafetyEndpoint: ai.outputs.contentSafetyEndpoint
    embeddingEndpoint: ai.outputs.embeddingEndpoint
    projectEndpoint: ai.outputs.projectEndpoint
    projectResourceId: ai.outputs.projectResourceId
    decisionDeployment: ai.outputs.decisionDeployment
  }
  compute: {
    registryName: compute.outputs.registryName
    registryLoginServer: compute.outputs.registryLoginServer
    environmentId: compute.outputs.environmentId
  }
  gateway: { gatewayUrl: gateway.outputs.gatewayUrl }
}
output AZURE_RESOURCE_GROUP string = rg.name
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = compute.outputs.registryLoginServer
output AZURE_AI_PROJECT_ENDPOINT string = ai.outputs.projectEndpoint
output APIM_GATEWAY_URL string = gateway.outputs.gatewayUrl
