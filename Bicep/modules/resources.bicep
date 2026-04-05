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

var storageAccountName = 'projpg${uniqueString(resourceGroup().id)}'
var appInsightsName = '${functionAppName}-ai'
var keyVaultName = 'kv-${uniqueString(resourceGroup().id)}'  

var staticAppSettings = [
  for setting in appSettings: {
    name: setting.name
    value: setting.value
  }
]

var dynamicFunctionAppSettings = [
  {
    name: 'AzureWebJobsStorage'
    value: 'DefaultEndpointsProtocol=https;AccountName=${storageAccountName};AccountKey=${storageAccount.listKeys().keys[0].value};EndpointSuffix=${environment().suffixes.storage}'
  }
  {
    name: 'APPINSIGHTS_INSTRUMENTATIONKEY'
    value: applicationInsights.properties.InstrumentationKey
  }
  {
    name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
    value: applicationInsights.properties.ConnectionString
  }
  {
    name: 'StorageAccountName'
    value: storageAccountName
  }

]

var functionAppKeyVaultReferences = [for secret in keyReferences: { 
  name: secret.name
  value: '@Microsoft.KeyVault(SecretUri=https://${keyVaultName}.vault.azure.net/secrets/${secret.name})'
}]

// Storage Account Resource with 'Hot' access tier
resource storageAccount 'Microsoft.Storage/storageAccounts@2021-04-01' = {
  name: storageAccountName
  location: location
  sku: {
    name: 'Standard_LRS'  // Standard Locally Redundant Storage
  }
  kind: 'StorageV2'  // Version 2 to support all storage types
  properties: {
    accessTier: 'Hot'  // Set the access tier to 'Hot'
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: true  // Enable public access to blobs
  }
}

// Define the Blob Service for the Storage Account
resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2021-04-01' = {
  parent: storageAccount
  name: 'default'  // Blob service always has the 'default' name
  properties: {}  // Empty properties
}

// Blob Container: 'inbound'
resource inboundContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: inboundBlobStorageName  // Just specify the container name
  properties: {
    publicAccess: 'Blob'  // Optional: Control public access (None, Blob, or Container)
  }
}

// Blob Container: 'alreadyProcessed'
resource alreadyProcessedContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: alreadyProcessedBlobStorageName  // Just specify the container name
  properties: {
    publicAccess: 'Blob'  // Optional: Control public access (None, Blob, or Container)
  }
}

// Blob Container: 'captions'
resource captionsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: captionsBlobStorageName  // Just specify the container name
  properties: {
    publicAccess: 'Blob'  // Optional: Control public access (None, Blob, or Container)
  }
}

// Blob Container: 'outbound'
resource outboundContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: outboundBlobStorageName  // Just specify the container name
  properties: {
    publicAccess: 'Blob'  // Optional: Control public access (None, Blob, or Container)
  }
}

// Blob Container 'font'
resource fontContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: fontBlobStorageName  // Just specify the container name
  properties: {
    publicAccess: 'None'  // Optional: Control public access (None, Blob, or Container)
  }
}

// Blob Container 'logo'
resource logoContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: logoBlobStorageName  // Just specify the container name
  properties: {
    publicAccess: 'None'  // Optional: Control public access (None, Blob, or Container)
  }
}

// Blob Container 'cookie'
resource cookieContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: cookieBlobStorageName  // Just specify the container name
  properties: {
    publicAccess: 'None'  // Optional: Control public access (None, Blob, or Container)
  }
}

resource srtContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: srtBlobStorageName  // Just specify the container name
  properties: {
    publicAccess: 'None'  // Optional: Control public access (None, Blob, or Container)
  }
}

// Blob Container 'reel-container-tracking' — for idempotency tracking
resource reelContainerTrackingStore 'Microsoft.Storage/storageAccounts/blobServices/containers@2021-04-01' = {
  parent: blobService  // Set the Blob Service as the parent
  name: reelContainerTrackingStorageName  // Tracking store for Instagram reel upload idempotency
  properties: {
    publicAccess: 'None'  // Private — for internal tracking only
  }
}

// Define the lifecycle management policy
resource storageLifecyclePolicy 'Microsoft.Storage/storageAccounts/managementPolicies@2021-04-01' = {
  name: 'default'
  parent: storageAccount  // Set the storage account as the parent
  properties: {
    policy: {
      rules: [
        {
          enabled: true
          name: 'DeleteBlobsOlderThan24HoursInbound'
          type: 'Lifecycle'
          definition: {
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: 1
                }
              }
            }
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                '${inboundBlobStorageName}/'  // Match the blobs in the inbound container
              ]
            }
          }
        }
        {
          enabled: true
          name: 'DeleteBlobsOlderThan72HoursAlreadyProcessed'
          type: 'Lifecycle'
          definition: {
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: 3
                }
              }
            }
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                '${alreadyProcessedBlobStorageName}/'  // Match the blobs in the already processed container
              ]
            }
          }
        }
        {
          enabled: true
          name: 'DeleteBlobsOlderThan72HoursSrt'
          type: 'Lifecycle'
          definition: {
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: 3
                }
              }
            }
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                '${srtBlobStorageName}/'  // Match the blobs in the srt container
              ]
            }
          }
        }
        {
          enabled: true
          name: 'DeleteBlobsOlderThan24HoursCaptions'
          type: 'Lifecycle'
          definition: {
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: 1
                }
              }
            }
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                '${captionsBlobStorageName}/'  // Match the blobs in the captions container
              ]
            }
          }
        }
        {
          enabled: true
          name: 'DeleteBlobsOlderThan24HoursOutbound'
          type: 'Lifecycle'
          definition: {
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: 1
                }
              }
            }
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                '${outboundBlobStorageName}/'  // Match the blobs in the outbound container
              ]
            }
          }
        }
                {
          enabled: true
          name: 'DeleteBlobsOlderThan72HoursReelContainerTracking'
          type: 'Lifecycle'
          definition: {
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: 3
                }
              }
            }
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                '${reelContainerTrackingStorageName}/'  // Match the blobs in the reel tracking container
              ]
            }
          }
        }
      ]
    }
  }
}


// App Service Plan
resource appServicePlan 'Microsoft.Web/serverfarms@2021-02-01' = {
  name: appServicePlanName
  location: location
  sku: {
    tier: 'Dynamic'
    name: 'Y1'
    capacity: 1 // Specify capacity if needed; can be omitted for Dynamic
  }
  kind: 'Linux' // This defines the app service plan as Linux
  properties: {
    reserved: true // This makes it a Linux host
  }
}

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2021-06-01' = {
  name: logAnalyticsWorkspaceName
  location: location
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

// Application Insights
resource applicationInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logAnalytics.id  // Linking to the Log Analytics workspace
  }
}

// Key Vault
resource keyVault 'Microsoft.KeyVault/vaults@2021-06-01-preview' = {
  name: keyVaultName
  location: location
  properties: {
    sku: {
      family: 'A'
      name: 'standard'
    }
    tenantId: subscription().tenantId
    accessPolicies: [
      {
        tenantId: subscription().tenantId
        objectId: functionApp.identity.principalId  // Grant the function app access to the Key Vault
        permissions: {
          secrets: [
            'get'
            'list'
          ]
        }
      }
    ]
    enabledForTemplateDeployment: true
  }
}

// Deploy each secret in the Key Vault using a loop
resource keyVaultSecrets 'Microsoft.KeyVault/vaults/secrets@2021-06-01-preview' = [for secret in keyReferences: {
  parent: keyVault
  name: secret.name
  properties: {
    value: secret.value
  }
}]

// Function App with Managed Identity
resource functionApp 'Microsoft.Web/sites@2022-03-01' = {
  name: functionAppName
  location: location
  kind: 'functionapp,linux'
  properties: {
    serverFarmId: appServicePlan.id
    httpsOnly: true
    reserved: true
    siteConfig: {
      linuxFxVersion: 'PYTHON|3.11' // Specify the desired Python version here
      appSettings: concat(staticAppSettings, dynamicFunctionAppSettings, functionAppKeyVaultReferences)
    }
  } 
  identity: {
    type: 'SystemAssigned'
  }
} 
