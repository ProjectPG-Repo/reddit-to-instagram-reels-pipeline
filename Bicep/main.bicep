targetScope = 'subscription'

param resourceGroupName string
param location string
param functionAppName string
param appServicePlanName string
param keyReferences array
param appSettings array
param logAnalyticsWorkspaceName string
param inboundBlobStorageName string
param alreadyProcessedBlobStorageName string
param captionsBlobStorageName string
param outboundBlobStorageName string
param fontBlobStorageName string
param logoBlobStorageName string
param cookieBlobStorageName string
param srtBlobStorageName string
param reelContainerTrackingStorageName string

resource rg 'Microsoft.Resources/resourceGroups@2021-04-01' = {
  name: resourceGroupName
  location: location
}

module resources 'modules/resources.bicep' = {
  scope: rg
  name: 'resourcesDeployment'
  params: {
    location: location
    functionAppName: functionAppName
    appServicePlanName: appServicePlanName
    keyReferences: keyReferences
    appSettings: appSettings
    logAnalyticsWorkspaceName: logAnalyticsWorkspaceName
    inboundBlobStorageName: inboundBlobStorageName
    alreadyProcessedBlobStorageName: alreadyProcessedBlobStorageName
    captionsBlobStorageName: captionsBlobStorageName
    outboundBlobStorageName: outboundBlobStorageName
    fontBlobStorageName : fontBlobStorageName
    logoBlobStorageName : logoBlobStorageName
    cookieBlobStorageName : cookieBlobStorageName
    srtBlobStorageName : srtBlobStorageName
    reelContainerTrackingStorageName: reelContainerTrackingStorageName
  }
}
